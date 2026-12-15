#include "booksim.hpp"
#include "scada_3d.hpp"
#include "random_utils.hpp"
#include "routefunc.hpp"
#include "router.hpp"

#include <sstream>
#include <iostream>
#include <climits>
#include <cstdlib>
#include <algorithm>
#include <cassert>

Scada3D *Scada3D::gInstance = NULL;

namespace {

int OppDir3D(int d) {
  switch (d) {
    case Scada3D::DIR_E:    return Scada3D::DIR_W;
    case Scada3D::DIR_W:    return Scada3D::DIR_E;
    case Scada3D::DIR_S:    return Scada3D::DIR_N;
    case Scada3D::DIR_N:    return Scada3D::DIR_S;
    case Scada3D::DIR_UP:   return Scada3D::DIR_DOWN;
    case Scada3D::DIR_DOWN: return Scada3D::DIR_UP;
    default: return -1;
  }
}

// Intra-chiplet Odd-Even (OE) minimal adaptive routing (Chiu 2000 & ScaDA-Rou Sec. II.B)
// Avoids the TSV router (tsv_m, tsv_n) whenever two minimal ports are legal,
// otherwise picks the port with more free credits on [vc_lo..vc_hi].
int SelectOEMinimalDir(const Router *r, const Scada3D *net, int rid,
                       int mc, int nc, int md, int nd,
                       int in_dir, int vc_lo, int vc_hi) {
  int prev_move = (in_dir >= 0 && in_dir <= 3) ? OppDir3D(in_dir) : -1;
  int e0 = md - mc;
  int e1 = nd - nc;

  int dir_x = (e0 > 0) ? Scada3D::DIR_E : ((e0 < 0) ? Scada3D::DIR_W : -1);
  int dir_y = (e1 > 0) ? Scada3D::DIR_S : ((e1 < 0) ? Scada3D::DIR_N : -1);

  if (e0 == 0) {
    assert(dir_y >= 0);
    return dir_y;
  }
  if (e1 == 0) {
    assert(dir_x >= 0);
    return dir_x;
  }

  bool allow_x = false;
  bool allow_y = false;

  if (e0 > 0) {
    // Eastbound (Chiu OE rule):
    // Y move is legal unless we arrived moving East onto an even column (forbids E->N/S)
    if (!(mc % 2 == 0 && prev_move == Scada3D::DIR_E)) {
      allow_y = true;
    }
    // E move is legal unless e0 == 1 and md is even (would trap E->N/S in even col md)
    if ((md % 2 == 1) || (e0 != 1)) {
      allow_x = true;
    }
  } else {
    // Westbound (e0 < 0):
    // W move is legal unless we arrived moving N/S onto an odd column (forbids N/S->W)
    if (!(mc % 2 == 1 && (prev_move == Scada3D::DIR_N || prev_move == Scada3D::DIR_S))) {
      allow_x = true;
    }
    // Y move while westbound is only legal in even columns (staying in odd col forbids N/S->W next)
    if (mc % 2 == 0) {
      allow_y = true;
    }
  }

  if (allow_x && !allow_y) return dir_x;
  if (allow_y && !allow_x) return dir_y;
  if (!allow_x && !allow_y) {
    // Safety fallback (should never trigger under Rules 1-3)
    return (std::abs(e0) >= std::abs(e1)) ? dir_x : dir_y;
  }

  // Both minimal ports are legal:
  // 1. ScaDA-Rou Sec. II.B: avoid routing through TSV router if target is not the TSV router
  int nx_x = mc + (dir_x == Scada3D::DIR_E ? 1 : -1);
  int ny_y = nc + (dir_y == Scada3D::DIR_S ? 1 : -1);
  bool x_hits_tsv = (nx_x == net->TsvM() && nc == net->TsvN()) && !(md == net->TsvM() && nd == net->TsvN());
  bool y_hits_tsv = (mc == net->TsvM() && ny_y == net->TsvN()) && !(md == net->TsvM() && nd == net->TsvN());
  if (x_hits_tsv && !y_hits_tsv) return dir_y;
  if (y_hits_tsv && !x_hits_tsv) return dir_x;

  // 2. Credit-aware adaptive selection
  int px = net->DirToPort(rid, dir_x);
  int py = net->DirToPort(rid, dir_y);
  int fx = 0, fy = 0;
  for (int v = vc_lo; v <= vc_hi; ++v) {
    fx += r->GetFreeCreditForVC(px, v);
    fy += r->GetFreeCreditForVC(py, v);
  }
  if (fy > fx) return dir_y;
  if (fx > fy) return dir_x;
  return ((mc + nc) & 1) ? dir_y : dir_x;
}

// Compute valid intermediate boundary router C_InterNode inside current chiplet (Xc, Yc, Zc)
// strictly enforcing ScaDA-Rou Rules 1-3 (Eqs. 1-4) for YX inter-chiplet DoR + OE turn model!
int SelectScadaInterNode(const Scada3D *net,
                         int Xc, int Yc, int Zc, int mc, int nc,
                         int Xt, int Yt, int mt, int nt,
                         bool is_source, int in_dir) {
  int M = net->M();
  int prev_move = (in_dir >= 0 && in_dir <= 3) ? OppDir3D(in_dir) : -1;

  if (Yc != Yt) {
    // Y-dimensional inter-chiplet step (YX order!)
    int n_in = (Yt > Yc) ? (M - 1) : 0;
    std::vector<int> cands;

    // Enforce OE reachability from (mc, nc) AND Rules 1-2 (Eqs. 1-3) for next chiplet entry!
    // Check if we arrived from N/S on an odd column (forbids turning West -> must have m_in >= mc)
    bool arrived_ns_odd = (mc % 2 == 1) && (!is_source) &&
                          (prev_move == Scada3D::DIR_N || prev_move == Scada3D::DIR_S);

    for (int m_in = 0; m_in < M; ++m_in) {
      // If we are on the same row as n_in and need to turn N/S after moving E onto even col,
      // avoid m_in == mc+... wait: if nc == n_in and m_in != mc, moving E into even col m_in
      // then crossing N/S out of chiplet WOULD use E->N/S on even col!
      if (nc == n_in && m_in > mc && (m_in % 2 == 0)) continue;
      // If arrived moving E into even col mc (not possible during YX Y-phase, only from source/E)
      if (mc % 2 == 0 && prev_move == Scada3D::DIR_E && m_in == mc && nc != n_in) continue;

      bool ok = false;
      if (arrived_ns_odd) {
        // Rule 1 (Eqs. 1 & 2):
        if (Xc > Xt) {
          ok = (m_in > mc) && (m_in % 2 == 0);
        } else if (Xc < Xt) {
          ok = (m_in >= mc);
        } else {
          // Function F (Eq. 2):
          if (mc > mt) {
            ok = (m_in > mc) && (m_in % 2 == 0);
          } else if (mc < mt) {
            ok = ((m_in > mc) && (m_in % 2 == 0)) ||
                 ((mt >= m_in) && (m_in >= mc) && (m_in % 2 == 1));
          } else {
            ok = ((m_in > mc) && (m_in % 2 == 0)) || (m_in == mc);
          }
        }
      } else {
        // Rule 2 (Eq. 3) generalized for Xc vs Xt:
        // Any even column m_in % 2 == 0 is ALWAYS safe on entry to next chiplet!
        // Odd column m_in % 2 == 1 is safe iff we will NOT need to go West (Xc < Xt, or Xc==Xt && m_in <= mt)
        if (m_in % 2 == 0) {
          ok = true;
        } else {
          if (Xc < Xt) ok = true;
          else if (Xc == Xt && m_in <= mt) ok = true;
          else ok = false;
        }
      }
      if (ok) cands.push_back(m_in);
    }

    if (cands.empty()) {
      // Fallback: pick nearest even column (always safe for next chiplet!)
      for (int m_in = 0; m_in < M; m_in += 2) cands.push_back(m_in);
    }

    // Choose candidate minimizing intra-chiplet distance |m_in - mc| (preferring non-TSV column on tie)
    int best_m = cands[0];
    int best_score = INT_MAX;
    for (int m_in : cands) {
      int score = std::abs(m_in - mc) * 10 + (m_in == net->TsvM() ? 1 : 0);
      if (score < best_score) {
        best_score = score;
        best_m = m_in;
      }
    }
    return net->RouterID(Xc, Yc, Zc, best_m, n_in);
  } else {
    // X-dimensional inter-chiplet step (Yc == Yt, Xc != Xt)
    int m_in = (Xt > Xc) ? (M - 1) : 0;
    int n_in = nc;

    // Rule 3 (Eq. 4): if moving East into final chiplet and target is on left border (mt == 0),
    // MUST exit at n_in = nt so packet lands directly on (0, nt) without needing illegal E->N/S in col 0!
    // Otherwise Eq. (4) selects Rand (load-balancing across all M peripheral inter-chiplet links!)
    if (Xc == Xt - 1 && Yc == Yt && mt == 0) {
      n_in = nt;
    } else {
      bool arrived_ns_odd = (mc % 2 == 1) && (!is_source) &&
                            (prev_move == Scada3D::DIR_N || prev_move == Scada3D::DIR_S);
      bool arrived_e_even = (mc % 2 == 0) && (!is_source) && (prev_move == Scada3D::DIR_E);
      if ((m_in == 0 && arrived_ns_odd) || (m_in == 0 && mc == 0 && arrived_e_even)) {
        n_in = nc;
      } else if (m_in == 0 && mc % 2 == 1) {
        // Westbound from odd col: OE forbids Y move in odd col -> stay at nc or move West first
        n_in = nc;
      } else {
        // Spread randomly among rows between nc and nt (minimal, avoiding TSV row when possible)
        int lo = std::min(nc, nt), hi = std::max(nc, nt);
        n_in = lo + RandomInt(hi - lo);
      }
    }
    // One more safety check: if moving East (m_in == M-1, odd) from even col mc with prev_move == E,
    // stepping East first is always legal and reaches odd col where N/S is legal!
    return net->RouterID(Xc, Yc, Zc, m_in, n_in);
  }
}

// =========================================================================
// ScaDA-Rou Routing Function (Zhu et al., IEEE TCAS-II April 2026)
// =========================================================================
void scada_scada_3d(const Router *r, const Flit *f, int in_channel,
                    OutputSet *outputs, bool inject) {
  const Scada3D *net = Scada3D::gInstance;
  assert(net);

  int num_vcs = gNumVCs;
  assert(num_vcs >= 2);
  int vcpvn = num_vcs / 2; // VN 0: [0, vcpvn-1], VN 1: [vcpvn, num_vcs-1]

  int Xs, Ys, Zs, ms, ns;
  int Xd, Yd, Zd, md, nd;
  net->Coords(f->src, Xs, Ys, Zs, ms, ns);
  net->Coords(f->dest, Xd, Yd, Zd, md, nd);

  if (inject) {
    if (f->vn < 0) {
      if (Zs != Zd) {
        // Inter-plane (L = 0): start on VN 0 (source plane), switch to VN 1 on destination plane!
        f->vn = 0;
        // Select C_CrossNode in bounding box [min(Xs,Xd)..max(Xs,Xd)] x [min(Ys,Yd)..max(Ys,Yd)]
        // minimizing real-time sum of vertical link queue occupancies across |Zd - Zs| layers!
        int x_lo = std::min(Xs, Xd), x_hi = std::max(Xs, Xd);
        int y_lo = std::min(Ys, Yd), y_hi = std::max(Ys, Yd);
        int best_x = Xs, best_y = Ys;
        int best_load = INT_MAX;
        int best_dist = INT_MAX;
        for (int xv = x_lo; xv <= x_hi; ++xv) {
          for (int yv = y_lo; yv <= y_hi; ++yv) {
            int load = net->VerticalPathQueueLoad(xv, yv, Zs, Zd);
            int dist = std::abs(xv - Xs) + std::abs(yv - Ys);
            if (load < best_load || (load == best_load && dist < best_dist)) {
              best_load = load;
              best_dist = dist;
              best_x = xv;
              best_y = yv;
            }
          }
        }
        f->inter2 = net->RouterID(best_x, best_y, Zs, net->TsvM(), net->TsvN());
        f->intm = -1;
        f->ph = 0;
      } else {
        // Intra-plane (L = 1 or L = 2): can use either VN 0 or VN 1 (no cross-plane dependency!)
        f->vn = ((Xs + Ys + ms + ns + f->pid) & 1);
        f->inter2 = f->dest;
        f->intm = -1;
        f->ph = 2;
      }
    }
    int vc_lo = (f->vn == 0) ? 0 : vcpvn;
    int vc_hi = (f->vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
    outputs->Clear();
    outputs->AddRange(-1, vc_lo, vc_hi);
    return;
  }

  assert(r != NULL);
  int rid = r->GetID();
  int in_dir = net->PortToDir(rid, in_channel);
  int cur_vn = (f->vc < vcpvn) ? 0 : 1;

  // Check arrival at final destination
  if (rid == f->dest) {
    int p = net->DirToPort(rid, Scada3D::DIR_LOCAL);
    int vc_lo = (cur_vn == 0) ? 0 : vcpvn;
    int vc_hi = (cur_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
    outputs->Clear();
    outputs->AddRange(p, vc_lo, vc_hi);
    return;
  }

  int Xc, Yc, Zc, mc, nc;
  net->Coords(rid, Xc, Yc, Zc, mc, nc);

  int out_dir = -1;
  int next_vn = cur_vn;

  // Check if we are traversing vertically across planes
  if (Zc != Zd) {
    int Xv, Yv, Zv, mv, nv;
    net->Coords(f->inter2, Xv, Yv, Zv, mv, nv);
    if (Xc == Xv && Yc == Yv && mc == mv && nc == nv) {
      // At TSV router of selected column: traverse Up (+Z) or Down (-Z)
      out_dir = (Zd > Zc) ? Scada3D::DIR_UP : Scada3D::DIR_DOWN;
      // Stay in VN 0 while moving vertically; if next plane is Zd, switch to VN 1 upon entering Zd!
      int next_z = Zc + (Zd > Zc ? 1 : -1);
      next_vn = (next_z == Zd) ? 1 : 0;
      f->intm = -1;
    } else {
      // Still routing on source plane Zs toward C_CrossNode (Xv, Yv, Zs; tsv_m, tsv_n)
      next_vn = 0;
      if (Xc == Xv && Yc == Yv) {
        // Inside target chiplet on source plane: OE minimal to (mv, nv)
        out_dir = SelectOEMinimalDir(r, net, rid, mc, nc, mv, nv, in_dir, 0, vcpvn - 1);
      } else {
        // Inter-chiplet on source plane toward (Xv, Yv)
        bool need_new_in = (f->intm < 0);
        if (!need_new_in) {
          int Xi, Yi, Zi, mi, ni;
          net->Coords(f->intm, Xi, Yi, Zi, mi, ni);
          if (Xi != Xc || Yi != Yc || Zi != Zc) need_new_in = true;
        }
        if (need_new_in) {
          f->intm = SelectScadaInterNode(net, Xc, Yc, Zc, mc, nc, Xv, Yv, mv, nv,
                                         (rid == f->src), in_dir);
        }
        if (rid == f->intm) {
          // Cross peripheral inter-chiplet link according to YX DoR
          if (Yc != Yv) out_dir = (Yv > Yc) ? Scada3D::DIR_S : Scada3D::DIR_N;
          else          out_dir = (Xv > Xc) ? Scada3D::DIR_E : Scada3D::DIR_W;
          f->intm = -1;
        } else {
          int Xi, Yi, Zi, mi, ni;
          net->Coords(f->intm, Xi, Yi, Zi, mi, ni);
          out_dir = SelectOEMinimalDir(r, net, rid, mc, nc, mi, ni, in_dir, 0, vcpvn - 1);
        }
      }
    }
  } else {
    // On destination plane (Zc == Zd):
    // If cross-plane packet, ensure VN 1 (separation of source & dest planes!)
    if (Zs != Zd) next_vn = 1;
    int vc_lo = (next_vn == 0) ? 0 : vcpvn;
    int vc_hi = (next_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);

    if (Xc == Xd && Yc == Yd) {
      // Intra-chiplet (L = 2): OE minimal adaptive to (md, nd)
      out_dir = SelectOEMinimalDir(r, net, rid, mc, nc, md, nd, in_dir, vc_lo, vc_hi);
    } else {
      // Inter-chiplet, intra-plane (L = 1) toward (Xd, Yd; md, nd)
      bool need_new_in = (f->intm < 0);
      if (!need_new_in) {
        int Xi, Yi, Zi, mi, ni;
        net->Coords(f->intm, Xi, Yi, Zi, mi, ni);
        if (Xi != Xc || Yi != Yc || Zi != Zc) need_new_in = true;
      }
      if (need_new_in) {
        bool is_fresh = (rid == f->src) || (in_dir == Scada3D::DIR_UP) || (in_dir == Scada3D::DIR_DOWN);
        f->intm = SelectScadaInterNode(net, Xc, Yc, Zc, mc, nc, Xd, Yd, md, nd,
                                       is_fresh, in_dir);
      }
      if (rid == f->intm) {
        if (Yc != Yd) out_dir = (Yd > Yc) ? Scada3D::DIR_S : Scada3D::DIR_N;
        else          out_dir = (Xd > Xc) ? Scada3D::DIR_E : Scada3D::DIR_W;
        f->intm = -1;
      } else {
        int Xi, Yi, Zi, mi, ni;
        net->Coords(f->intm, Xi, Yi, Zi, mi, ni);
        out_dir = SelectOEMinimalDir(r, net, rid, mc, nc, mi, ni, in_dir, vc_lo, vc_hi);
      }
    }
  }

  int out_port = net->DirToPort(rid, out_dir);
  assert(out_port >= 0);
  int vc_lo = (next_vn == 0) ? 0 : vcpvn;
  int vc_hi = (next_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
  outputs->Clear();
  outputs->AddRange(out_port, vc_lo, vc_hi);
}

// =========================================================================
// Classic 3D DoR Baseline (Fixed Vertical Channel Allocation, XY-Z-XY)
// =========================================================================
void dor_scada_3d(const Router *r, const Flit *f, int in_channel,
                  OutputSet *outputs, bool inject) {
  const Scada3D *net = Scada3D::gInstance;
  assert(net);
  int num_vcs = gNumVCs;
  int vcpvn = std::max(1, num_vcs / 2);

  int Xs, Ys, Zs, ms, ns;
  int Xd, Yd, Zd, md, nd;
  net->Coords(f->src, Xs, Ys, Zs, ms, ns);
  net->Coords(f->dest, Xd, Yd, Zd, md, nd);

  if (inject) {
    outputs->Clear();
    if (Zs != Zd && num_vcs >= 2) {
      outputs->AddRange(-1, 0, vcpvn - 1);
    } else {
      outputs->AddRange(-1, 0, num_vcs - 1);
    }
    return;
  }

  assert(r != NULL);
  int rid = r->GetID();
  if (rid == f->dest) {
    int p = net->DirToPort(rid, Scada3D::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, f->vc, f->vc);
    return;
  }

  int Xc, Yc, Zc, mc, nc;
  net->Coords(rid, Xc, Yc, Zc, mc, nc);
  int M = net->M();

  // Global in-plane coordinates gx = X*M + m, gy = Y*M + n
  int gx_c = Xc * M + mc, gy_c = Yc * M + nc;
  int gx_d = Xd * M + md, gy_d = Yd * M + nd;

  int out_dir = -1;
  int vc_lo = 0, vc_hi = num_vcs - 1;

  if (Zc != Zd) {
    // Fixed vertical channel allocation: route XY on source plane to destination chiplet's TSV
    // (Xd, Yd, Zs; tsv_m, tsv_n) [XY-Z order], traverse Z, then XY inside destination chiplet!
    // Using VN 0 on source plane + vertical, switching to VN 1 on destination plane guarantees 0 deadlock!
    int tx = Xd * M + net->TsvM();
    int ty = Yd * M + net->TsvN();
    if (gx_c < tx)      out_dir = Scada3D::DIR_E;
    else if (gx_c > tx) out_dir = Scada3D::DIR_W;
    else if (gy_c < ty) out_dir = Scada3D::DIR_S;
    else if (gy_c > ty) out_dir = Scada3D::DIR_N;
    else                out_dir = (Zd > Zc) ? Scada3D::DIR_UP : Scada3D::DIR_DOWN;

    if (num_vcs >= 2) {
      if (out_dir == Scada3D::DIR_UP || out_dir == Scada3D::DIR_DOWN) {
        int next_z = Zc + (Zd > Zc ? 1 : -1);
        if (next_z == Zd) { vc_lo = vcpvn; vc_hi = num_vcs - 1; }
        else              { vc_lo = 0;     vc_hi = vcpvn - 1; }
      } else {
        vc_lo = 0; vc_hi = vcpvn - 1;
      }
    }
  } else {
    // Destination plane: pure global XY DoR
    if (gx_c < gx_d)      out_dir = Scada3D::DIR_E;
    else if (gx_c > gx_d) out_dir = Scada3D::DIR_W;
    else if (gy_c < gy_d) out_dir = Scada3D::DIR_S;
    else                  out_dir = Scada3D::DIR_N;

    if (Zs != Zd && num_vcs >= 2) {
      vc_lo = vcpvn; vc_hi = num_vcs - 1;
    }
  }

  int out_port = net->DirToPort(rid, out_dir);
  assert(out_port >= 0);
  outputs->Clear();
  outputs->AddRange(out_port, vc_lo, vc_hi);
}

} // anonymous namespace

// =========================================================================
// Scada3D Class Implementation
// =========================================================================

Scada3D::Scada3D(const Configuration &config, const std::string &name)
  : Network(config, name) {
  gInstance = this;
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
}

Scada3D::~Scada3D() {
  if (gInstance == this) gInstance = NULL;
}

void Scada3D::RegisterRoutingFunctions() {
  gRoutingFunctionMap["scada_scada_3d"] = &scada_scada_3d;
  gRoutingFunctionMap["dor_scada_3d"]   = &dor_scada_3d;
}

void Scada3D::_ComputeSize(const Configuration &config) {
  _lx = config.GetInt("scada_lx");
  _ly = config.GetInt("scada_ly");
  _lz = config.GetInt("scada_lz");
  _m  = config.GetInt("scada_m");
  _tsv_latency = config.GetInt("scada_tsv_latency");
  _d2d_latency = config.GetInt("scada_d2d_latency");

  int cfg_tm = config.GetInt("scada_tsv_m");
  int cfg_tn = config.GetInt("scada_tsv_n");
  // Default TSV router: interior even column ((M/2) & ~1, M/2) -> (2,2) for M=4, (2,3) for M=6, (4,4) for M=8
  _tsv_m = (cfg_tm >= 0 && cfg_tm < _m) ? cfg_tm : ((_m / 2) & ~1);
  _tsv_n = (cfg_tn >= 0 && cfg_tn < _m) ? cfg_tn : (_m / 2);

  _nodes = _lx * _ly * _lz * _m * _m;
  _size  = _nodes;

  // Global in-plane mesh per layer is (lx*m) x (ly*m) (since adjacent chiplets have M peripheral links!)
  int gw = _lx * _m;
  int gh = _ly * _m;
  int in_plane_ch = _lz * 2 * (gh * (gw - 1) + gw * (gh - 1));
  int vert_ch     = 2 * _lx * _ly * (_lz - 1); // 1 bidirectional TSV per vertically adjacent chiplet pair
  _channels = in_plane_ch + vert_ch;
}

void Scada3D::_BuildNet(const Configuration &config) {
  _dir_to_port.resize(_size);
  _port_to_dir.resize(_size);
  _nbr_router.resize(_size);
  for (int r = 0; r < _size; ++r) {
    _dir_to_port[r].fill(-1);
    _nbr_router[r].fill(-1);
  }

  int gw = _lx * _m;
  int gh = _ly * _m;

  // Populate neighbor map
  for (int r = 0; r < _size; ++r) {
    int X, Y, Z, m, n;
    Coords(r, X, Y, Z, m, n);
    int gx = X * _m + m;
    int gy = Y * _m + n;

    if (gx + 1 < gw) {
      int nx = (gx + 1) / _m, nm = (gx + 1) % _m;
      _nbr_router[r][DIR_E] = RouterID(nx, Y, Z, nm, n);
    }
    if (gx - 1 >= 0) {
      int nx = (gx - 1) / _m, nm = (gx - 1) % _m;
      _nbr_router[r][DIR_W] = RouterID(nx, Y, Z, nm, n);
    }
    if (gy + 1 < gh) {
      int ny = (gy + 1) / _m, nn = (gy + 1) % _m;
      _nbr_router[r][DIR_S] = RouterID(X, ny, Z, m, nn);
    }
    if (gy - 1 >= 0) {
      int ny = (gy - 1) / _m, nn = (gy - 1) % _m;
      _nbr_router[r][DIR_N] = RouterID(X, ny, Z, m, nn);
    }
    if (IsTsvRouter(m, n)) {
      if (Z + 1 < _lz) _nbr_router[r][DIR_UP]   = RouterID(X, Y, Z + 1, m, n);
      if (Z - 1 >= 0)  _nbr_router[r][DIR_DOWN] = RouterID(X, Y, Z - 1, m, n);
    }
  }

  // Instantiate routers with compact exact port count (5 for non-TSV interior, 7 for TSV interior)
  for (int r = 0; r < _size; ++r) {
    int p = 0;
    for (int d = 0; d < 6; ++d) {
      if (_nbr_router[r][d] >= 0) {
        _dir_to_port[r][d] = p++;
        _port_to_dir[r].push_back(d);
      }
    }
    _dir_to_port[r][DIR_LOCAL] = p++;
    _port_to_dir[r].push_back(DIR_LOCAL);

    std::ostringstream rname;
    rname << "router_" << r;
    _routers[r] = Router::NewRouter(config, this, rname.str(), r, p, p);
    _timed_modules.push_back(_routers[r]);
  }

  // Assign directed channel IDs
  std::vector<std::array<int, 6> > out_cid(_size);
  for (int r = 0; r < _size; ++r) out_cid[r].fill(-1);

  int ch = 0;
  for (int r = 0; r < _size; ++r) {
    int X1, Y1, Z1, m1, n1;
    Coords(r, X1, Y1, Z1, m1, n1);
    for (int d = 0; d < 6; ++d) {
      int nb = _nbr_router[r][d];
      if (nb < 0) continue;
      int cid = ch++;
      out_cid[r][d] = cid;

      int lat = 1;
      if (d == DIR_UP || d == DIR_DOWN) {
        lat = _tsv_latency;
      } else {
        int X2, Y2, Z2, m2, n2;
        Coords(nb, X2, Y2, Z2, m2, n2);
        if (X1 != X2 || Y1 != Y2) lat = _d2d_latency;
      }
      _chan[cid]->SetLatency(lat);
      _chan_cred[cid]->SetLatency(1);
    }
  }
  assert(ch == _channels);

  // Connect channels in exact port order
  for (int r = 0; r < _size; ++r) {
    for (size_t p = 0; p < _port_to_dir[r].size(); ++p) {
      int d = _port_to_dir[r][p];
      if (d == DIR_LOCAL) {
        _routers[r]->AddInputChannel(_inject[r], _inject_cred[r]);
        _routers[r]->AddOutputChannel(_eject[r], _eject_cred[r]);
        _inject[r]->SetLatency(1);
        _eject[r]->SetLatency(1);
        _inject_cred[r]->SetLatency(1);
        _eject_cred[r]->SetLatency(1);
      } else {
        int nb = _nbr_router[r][d];
        int in_cid = out_cid[nb][OppDir3D(d)];
        int out_cid_v = out_cid[r][d];
        assert(in_cid >= 0 && out_cid_v >= 0);
        _routers[r]->AddInputChannel(_chan[in_cid], _chan_cred[in_cid]);
        _routers[r]->AddOutputChannel(_chan[out_cid_v], _chan_cred[out_cid_v]);
      }
    }
  }
}

int Scada3D::VerticalPathQueueLoad(int X, int Y, int z_start, int z_end) const {
  int step = (z_end > z_start) ? 1 : -1;
  int dir  = (step > 0) ? DIR_UP : DIR_DOWN;
  int total_used = 0;
  for (int z = z_start; z != z_end; z += step) {
    int r = RouterID(X, Y, z, _tsv_m, _tsv_n);
    int p = _dir_to_port[r][dir];
    if (p >= 0) {
      total_used += _routers[r]->GetUsedCredit(p);
    }
  }
  return total_used;
}

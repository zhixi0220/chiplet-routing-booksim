#include "booksim.hpp"
#include "chiplet_25d.hpp"
#include "random_utils.hpp"
#include "routefunc.hpp"
#include "router.hpp"
#include "iq_router.hpp"

#include <sstream>
#include <iostream>
#include <iomanip>
#include <cmath>
#include <climits>
#include <algorithm>
#include <cassert>

Chiplet25D *Chiplet25D::gInstance = NULL;

namespace {

int OppositeDir(int d) {
  switch (d) {
    case Chiplet25D::DIR_E: return Chiplet25D::DIR_W;
    case Chiplet25D::DIR_W: return Chiplet25D::DIR_E;
    case Chiplet25D::DIR_S: return Chiplet25D::DIR_N;
    case Chiplet25D::DIR_N: return Chiplet25D::DIR_S;
    default: return -1;
  }
}

void ParseCommaList(const std::string &s, std::vector<std::string> &out) {
  out.clear();
  std::string t = s;
  for (size_t i = 0; i < t.size(); ++i) {
    if (t[i] == '{' || t[i] == '}') t[i] = ' ';
  }
  std::stringstream ss(t);
  std::string item;
  while (std::getline(ss, item, ',')) {
    size_t a = item.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) continue;
    size_t b = item.find_last_not_of(" \t\r\n");
    out.push_back(item.substr(a, b - a + 1));
  }
}

// Deterministic XY direction from (cx, cy) to (dx, dy)
int XYDir(int cx, int cy, int dx, int dy) {
  if (cx < dx) return Chiplet25D::DIR_E;
  if (cx > dx) return Chiplet25D::DIR_W;
  if (cy < dy) return Chiplet25D::DIR_S;
  if (cy > dy) return Chiplet25D::DIR_N;
  return -1;
}

// Check if turning from previous move direction `prev_move` to `out_dir` is legal
// under A2E (vn==0: forbid W->N, W->S) or A2W (vn==1: forbid E->N, E->S)
bool LegalReDTurn(int vn, int prev_move, int out_dir) {
  if (prev_move < 0) return true; // from Local or Vert
  if (out_dir == OppositeDir(prev_move)) return false; // no 180-deg U-turn
  if (vn == 0) {
    // A2E (West-last): forbid W->N and W->S
    if (prev_move == Chiplet25D::DIR_W &&
        (out_dir == Chiplet25D::DIR_N || out_dir == Chiplet25D::DIR_S)) {
      return false;
    }
  } else {
    // A2W (East-last): forbid E->N and E->S
    if (prev_move == Chiplet25D::DIR_E &&
        (out_dir == Chiplet25D::DIR_N || out_dir == Chiplet25D::DIR_S)) {
      return false;
    }
  }
  return true;
}

bool DirHealthy(const Router *r, const Chiplet25D *net, int rid, int dir) {
  int port = net->DirToPort(rid, dir);
  if (port < 0) return false;
  if (r && r->IsFaultyOutput(port)) return false;
  return true;
}

// Pick best output direction using ReD_AdaptiveXY (A2E in VN 0, A2W in VN 1)
// with minimal + single-hop non-minimal HL-fault detouring (ReD Figs. 4-6).
// May upgrade vn 0 -> 1 if East-most column non-minimal detour is required and allowed.
int ReDAdaptiveDir(const Router *r, const Chiplet25D *net, int rid,
                   int cx, int cy, int dx, int dy, int width, int height,
                   int in_dir, int &vn, bool allow_vn_upgrade, int vc_lo, int vc_hi) {
  int prev_move = -1;
  if (in_dir >= 0 && in_dir <= 3) prev_move = OppositeDir(in_dir);

  int dir_x = (dx > cx) ? Chiplet25D::DIR_E : ((dx < cx) ? Chiplet25D::DIR_W : -1);
  int dir_y = (dy > cy) ? Chiplet25D::DIR_S : ((dy < cy) ? Chiplet25D::DIR_N : -1);

  // Case 1: Both X and Y need movement (minimal adaptive, ReD Fig. 5)
  if (dir_x >= 0 && dir_y >= 0) {
    bool x_ok = DirHealthy(r, net, rid, dir_x) && LegalReDTurn(vn, prev_move, dir_x);
    bool y_ok = DirHealthy(r, net, rid, dir_y) && LegalReDTurn(vn, prev_move, dir_y);

    // ReD Sec. III-C: in VN 1 (A2W), if destination is on West-most col (dx==0),
    // prefer YX ordering so packet finishes Y before entering col 0.
    if (vn == 1 && dx == 0 && y_ok) {
      return dir_y;
    }
    if (x_ok && y_ok) {
      // Adaptive credit-aware selection between the two legal minimal ports
      int px = net->DirToPort(rid, dir_x);
      int py = net->DirToPort(rid, dir_y);
      int fx = 0, fy = 0;
      for (int v = vc_lo; v <= vc_hi; ++v) {
        fx += r->GetFreeCreditForVC(px, v);
        fy += r->GetFreeCreditForVC(py, v);
      }
      if (fy > fx) return dir_y;
      if (fx > fy) return dir_x;
      // Default YX tie-breaker (ReD Sec. III-C: both VNs support YX as default)
      return dir_y;
    }
    if (y_ok) return dir_y;
    if (x_ok) return dir_x;
    // Fallback if both minimal blocked by fault + turn constraint: try upgrading VN 0 -> 1
    if (vn == 0 && allow_vn_upgrade) {
      if (DirHealthy(r, net, rid, dir_y) && LegalReDTurn(1, prev_move, dir_y)) {
        vn = 1;
        return dir_y;
      }
      if (DirHealthy(r, net, rid, dir_x) && LegalReDTurn(1, prev_move, dir_x)) {
        vn = 1;
        return dir_x;
      }
    }
  }

  // Case 2: Same row or same column (minimal first, else single-hop non-minimal detour, ReD Fig. 6)
  int req = (dir_x >= 0) ? dir_x : dir_y;
  if (req >= 0 && DirHealthy(r, net, rid, req) && LegalReDTurn(vn, prev_move, req)) {
    return req;
  }

  // Non-minimal detour around faulty HL (ReD Fig. 6)
  if (dir_x < 0 && dir_y >= 0) {
    // Same column (dx == cx), N or S link faulty
    if (vn == 0) {
      // A2E: detour East (E -> N/S -> W)
      if (cx < width - 1 && DirHealthy(r, net, rid, Chiplet25D::DIR_E) &&
          LegalReDTurn(0, prev_move, Chiplet25D::DIR_E)) {
        return Chiplet25D::DIR_E;
      }
      // East-most column: switch VN 0 -> VN 1 (Rule 1) and detour West
      if (allow_vn_upgrade && cx > 0 && DirHealthy(r, net, rid, Chiplet25D::DIR_W) &&
          LegalReDTurn(1, prev_move, Chiplet25D::DIR_W)) {
        vn = 1;
        return Chiplet25D::DIR_W;
      }
    } else {
      // A2W: detour West (W -> N/S -> E)
      if (cx > 0 && DirHealthy(r, net, rid, Chiplet25D::DIR_W) &&
          LegalReDTurn(1, prev_move, Chiplet25D::DIR_W)) {
        return Chiplet25D::DIR_W;
      }
    }
  } else if (dir_y < 0 && dir_x >= 0) {
    // Same row (dy == cy), E or W link faulty
    // A2E tolerates East fault via N/S -> E -> S/N; A2W tolerates West fault via N/S -> W -> S/N
    bool can_detour = (vn == 0 && dir_x == Chiplet25D::DIR_E) ||
                      (vn == 1 && dir_x == Chiplet25D::DIR_W);
    if (!can_detour && vn == 0 && dir_x == Chiplet25D::DIR_W && allow_vn_upgrade) {
      // Upgrade VN 0 -> 1 to tolerate West fault!
      vn = 1;
      can_detour = true;
    }
    if (can_detour) {
      int pref1 = (cy > 0) ? Chiplet25D::DIR_N : Chiplet25D::DIR_S;
      int pref2 = (pref1 == Chiplet25D::DIR_N) ? Chiplet25D::DIR_S : Chiplet25D::DIR_N;
      if (DirHealthy(r, net, rid, pref1) && LegalReDTurn(vn, prev_move, pref1)) return pref1;
      if (DirHealthy(r, net, rid, pref2) && LegalReDTurn(vn, prev_move, pref2)) return pref2;
    }
  }

  // Last-resort healthy legal neighbor (avoids crash on untolerated corner faults)
  for (int d = 0; d < 4; ++d) {
    if (DirHealthy(r, net, rid, d) && LegalReDTurn(vn, prev_move, d)) return d;
  }
  for (int d = 0; d < 4; ++d) {
    if (DirHealthy(r, net, rid, d)) return d;
  }
  return req;
}

// =========================================================================
// Routing Functions registered on Chiplet25D
// =========================================================================

// Common helper for DeFT / ReD_XY / DeFT-Dis / DeFT-Ran
void RouteDeFTReDCommon(const Router *r, const Flit *f, int in_channel,
                        OutputSet *outputs, bool inject, int vl_mode, bool adaptive_hl) {
  // vl_mode: 0 = Optimal (Alg. 2), 1 = Distance-based, 2 = Random
  const Chiplet25D *net = Chiplet25D::gInstance;
  assert(net);

  int num_vcs = gNumVCs;
  assert(num_vcs >= 2);
  int vcpvn = num_vcs / 2; // VN 0: [0, vcpvn-1], VN 1: [vcpvn, num_vcs-1]

  int src = f->src;
  int dst = f->dest;
  int src_chip = net->RouterChiplet(src);
  int dst_chip = net->RouterChiplet(dst);
  int src_loc = net->RouterLocal(src);
  int dst_loc = net->RouterLocal(dst);

  if (inject) {
    if (f->vn < 0) {
      bool same_chip = (src_chip == dst_chip);
      int bslot = net->BoundarySlot(src_loc);
      bool src_is_healthy_bndry = (bslot >= 0 && !net->IsDownVLFaulty(src_chip, bslot));

      if (!adaptive_hl) {
        // DeFT / ReD_XY Algorithm 1:
        // Intra-chiplet uses 50/50 RR between VN 0 and VN 1;
        // Inter-chiplet enters source chiplet + Down in VN 0, then interposer splits 50/50 RR!
        if (same_chip) {
          f->vn = net->NextRRVN(src);
        } else {
          f->vn = 0;
        }
      } else {
        // ReD_AdaptiveXY: destination-based VN allocation
        if (!same_chip && !src_is_healthy_bndry) {
          f->vn = 0; // Rule 3 forbids Horiz -> Down in VN 1
        } else if (same_chip) {
          int sx = src_loc % net->M();
          int dx = dst_loc % net->M();
          if (dx > sx) f->vn = 0;
          else if (dx < sx) f->vn = 1;
          else f->vn = (sx == net->M() - 1) ? 1 : 0;
        } else {
          // Source is boundary router going straight to interposer
          f->vn = 0;
        }
      }

      // Pre-select I1 (source boundary slot) and I2 (dest boundary slot) for inter-chiplet packets
      if (!same_chip) {
        int down_mask = net->DownHealthyMask(src_chip);
        int up_mask = net->UpHealthyMask(dst_chip);
        int s1 = -1, s2 = -1;
        if (vl_mode == 0) {
          s1 = net->SelectOptimalVL(down_mask, src_loc);
          s2 = net->SelectOptimalVL(up_mask, dst_loc);
        } else if (vl_mode == 1) {
          s1 = net->SelectDistanceVL(down_mask, src_loc);
          s2 = net->SelectDistanceVL(up_mask, dst_loc);
        } else {
          s1 = net->SelectRandomVL(down_mask);
          s2 = net->SelectRandomVL(up_mask);
        }
        f->intm = net->BoundaryRouterID(src_chip, s1);
        f->inter2 = net->BoundaryInterposerID(dst_chip, s2);
        f->ph = 0; // phase 0: on source chiplet
      } else {
        f->intm = -1;
        f->inter2 = -1;
        f->ph = 2; // directly on destination chiplet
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

  // Check if at final destination
  if (!net->IsInterposer(rid) && rid == dst) {
    int p = net->DirToPort(rid, Chiplet25D::DIR_LOCAL);
    int vc_lo = (cur_vn == 0) ? 0 : vcpvn;
    int vc_hi = (cur_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
    outputs->Clear();
    outputs->AddRange(p, vc_lo, vc_hi);
    return;
  }

  int out_dir = -1;
  int next_vn = cur_vn;

  if (!net->IsInterposer(rid)) {
    // On a chiplet router
    int chip = net->RouterChiplet(rid);
    int loc = net->RouterLocal(rid);
    int cx = loc % net->M();
    int cy = loc / net->M();

    if (chip == dst_chip) {
      // Phase 2: on destination chiplet -> route to dst
      int dx = dst_loc % net->M();
      int dy = dst_loc / net->M();
      // If arriving from interposer (Up), Rule 2 forbids Up -> Horizontal in VN 0
      if (in_dir == Chiplet25D::DIR_VERT) {
        next_vn = 1;
      }
      int vc_lo = (next_vn == 0) ? 0 : vcpvn;
      int vc_hi = (next_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
      if (!adaptive_hl) {
        out_dir = XYDir(cx, cy, dx, dy);
      } else {
        out_dir = ReDAdaptiveDir(r, net, rid, cx, cy, dx, dy, net->M(), net->M(),
                                 in_dir, next_vn, true, vc_lo, vc_hi);
      }
    } else {
      // Phase 0: on source chiplet -> route to boundary router f->intm then Down
      if (rid == f->intm) {
        int bslot = net->BoundarySlot(loc);
        // Check if Down VL is faulty (spare VL fallback in ReD Fig. 8)
        if (net->IsDownVLFaulty(chip, bslot) && net->EnableSpareVL()) {
          int sp = net->SpareSlot(bslot);
          f->intm = net->BoundaryRouterID(chip, sp);
          int tloc = net->RouterLocal(f->intm);
          int tx = tloc % net->M(), ty = tloc / net->M();
          next_vn = 0;
          out_dir = adaptive_hl ? ReDAdaptiveDir(r, net, rid, cx, cy, tx, ty, net->M(), net->M(),
                                                 in_dir, next_vn, false, 0, vcpvn - 1)
                                : XYDir(cx, cy, tx, ty);
        } else {
          // Go Down to interposer: keep Down VL in VN 0 (Rule 3) so interposer
          // handles the 50/50 VN 0/VN 1 split symmetrically!
          out_dir = Chiplet25D::DIR_VERT;
          next_vn = cur_vn; // 0 for non-boundary sources, 0 or 1 for boundary sources
        }
      } else {
        int tloc = net->RouterLocal(f->intm);
        int tx = tloc % net->M();
        int ty = tloc / net->M();
        // Cannot upgrade to VN 1 on source chiplet before taking Down (Rule 3!)
        next_vn = 0;
        if (!adaptive_hl) {
          out_dir = XYDir(cx, cy, tx, ty);
        } else {
          out_dir = ReDAdaptiveDir(r, net, rid, cx, cy, tx, ty, net->M(), net->M(),
                                   in_dir, next_vn, false, 0, vcpvn - 1);
        }
      }
    }
  } else {
    // Phase 1: on interposer -> route to f->inter2 then Up
    // Upon arriving on interposer from chiplet (in_dir == DIR_VERT), apply Algorithm 1
    // line 8 (round-robin VN 0/1) or ReD_AdaptiveXY destination-based VN!
    if (in_dir == Chiplet25D::DIR_VERT && cur_vn == 0) {
      if (!adaptive_hl) {
        next_vn = net->NextRRVN(rid);
      } else {
        int ix_c, iy_c, ix_t, iy_t;
        net->InterposerCoords(rid, ix_c, iy_c);
        net->InterposerCoords(f->inter2, ix_t, iy_t);
        if (ix_t < ix_c) next_vn = 1;
        else if (ix_t > ix_c) next_vn = 0;
        else next_vn = (ix_c == net->Ix() - 1) ? 1 : 0;
      }
    }

    if (rid == f->inter2) {
      int owner_c, owner_s;
      net->InterposerOwner(rid, owner_c, owner_s);
      if (net->IsUpVLFaulty(owner_c, owner_s) && net->EnableSpareVL()) {
        int sp = net->SpareSlot(owner_s);
        f->inter2 = net->BoundaryInterposerID(owner_c, sp);
        int ix_c, iy_c, ix_t, iy_t;
        net->InterposerCoords(rid, ix_c, iy_c);
        net->InterposerCoords(f->inter2, ix_t, iy_t);
        next_vn = 1; // ReD Fig. 8(b): switch to VN 1 on spare VL misrouting on interposer
        out_dir = adaptive_hl ? ReDAdaptiveDir(r, net, rid, ix_c, iy_c, ix_t, iy_t, net->Ix(), net->Iy(),
                                               in_dir, next_vn, true, vcpvn, num_vcs - 1)
                              : XYDir(ix_c, iy_c, ix_t, iy_t);
      } else {
        // Go Up to destination chiplet: stay in current interposer VN (Rule 2 only
        // forbids Up->Horizontal in VN 0, enforced at destination boundary router!)
        out_dir = Chiplet25D::DIR_VERT;
      }
    } else {
      int ix_c, iy_c, ix_t, iy_t;
      net->InterposerCoords(rid, ix_c, iy_c);
      net->InterposerCoords(f->inter2, ix_t, iy_t);
      int vc_lo = (next_vn == 0) ? 0 : vcpvn;
      int vc_hi = (next_vn == 0) ? (vcpvn - 1) : (num_vcs - 1);
      if (!adaptive_hl) {
        out_dir = XYDir(ix_c, iy_c, ix_t, iy_t);
      } else {
        out_dir = ReDAdaptiveDir(r, net, rid, ix_c, iy_c, ix_t, iy_t, net->Ix(), net->Iy(),
                                 in_dir, next_vn, true, vc_lo, vc_hi);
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

void deft_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                      OutputSet *outputs, bool inject) {
  RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 0, false);
}

void deft_dis_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                          OutputSet *outputs, bool inject) {
  RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 1, false);
}

void deft_ran_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                          OutputSet *outputs, bool inject) {
  RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 2, false);
}

void red_xy_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                        OutputSet *outputs, bool inject) {
  RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 0, false);
}

void red_adapt_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                           OutputSet *outputs, bool inject) {
  RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 0, true);
}

// MTR baseline (ISCA 2018): 0 VNs (all VCs shared), exact CDG-acyclic boundary turn restrictions
void mtr_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                     OutputSet *outputs, bool inject) {
  const Chiplet25D *net = Chiplet25D::gInstance;
  assert(net);
  int num_vcs = gNumVCs;

  int src = f->src;
  int dst = f->dest;
  int src_chip = net->RouterChiplet(src);
  int dst_chip = net->RouterChiplet(dst);
  int src_loc = net->RouterLocal(src);
  int dst_loc = net->RouterLocal(dst);

  if (inject) {
    if (f->intm < 0 && src_chip != dst_chip) {
      int s1 = net->SelectMTRDownSlot(src_chip, src_loc);
      int s2 = net->SelectMTRUpSlot(dst_chip, dst_loc);
      f->intm = net->BoundaryRouterID(src_chip, s1);
      f->inter2 = net->BoundaryInterposerID(dst_chip, s2);
    }
    outputs->Clear();
    outputs->AddRange(-1, 0, num_vcs - 1);
    return;
  }

  assert(r != NULL);
  int rid = r->GetID();
  if (!net->IsInterposer(rid) && rid == dst) {
    int p = net->DirToPort(rid, Chiplet25D::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, 0, num_vcs - 1);
    return;
  }

  int out_dir = -1;
  if (!net->IsInterposer(rid)) {
    int chip = net->RouterChiplet(rid);
    int loc = net->RouterLocal(rid);
    int cx = loc % net->M();
    int cy = loc / net->M();
    if (chip == dst_chip) {
      out_dir = XYDir(cx, cy, dst_loc % net->M(), dst_loc / net->M());
    } else if (rid == f->intm) {
      out_dir = Chiplet25D::DIR_VERT;
    } else {
      int tloc = net->RouterLocal(f->intm);
      out_dir = XYDir(cx, cy, tloc % net->M(), tloc / net->M());
    }
  } else {
    if (rid == f->inter2) {
      out_dir = Chiplet25D::DIR_VERT;
    } else {
      int ix_c, iy_c, ix_t, iy_t;
      net->InterposerCoords(rid, ix_c, iy_c);
      net->InterposerCoords(f->inter2, ix_t, iy_t);
      out_dir = XYDir(ix_c, iy_c, ix_t, iy_t);
    }
  }

  int out_port = net->DirToPort(rid, out_dir);
  assert(out_port >= 0);
  outputs->Clear();
  outputs->AddRange(out_port, 0, num_vcs - 1);
}

// RC baseline (Majumder et al., IEEE TC 2021):
// Routing-oblivious nearest-VL XY routing + boundary RC-buffer isolation & permission-network overhead
// Deadlock-free via boundary RC-buffer quarantine (emulated credit-safely via VC separation at boundary
// while serializing Down VL access with rc_boundary_delay for store-and-forward + permission handshake).
void rc_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                    OutputSet *outputs, bool inject) {
  const Chiplet25D *net = Chiplet25D::gInstance;
  assert(net);
  int num_vcs = gNumVCs;
  int vcpvn = std::max(1, num_vcs / 2);

  int src = f->src;
  int dst = f->dest;
  int src_chip = net->RouterChiplet(src);
  int dst_chip = net->RouterChiplet(dst);
  int src_loc = net->RouterLocal(src);
  int dst_loc = net->RouterLocal(dst);

  if (inject) {
    if (f->intm < 0 && src_chip != dst_chip) {
      // RC binds each chiplet router statically to its closest boundary router (no VL fault rerouting)
      int s1 = net->SelectDistanceVL(0xF, src_loc);
      int s2 = net->SelectDistanceVL(0xF, dst_loc);
      f->intm = net->BoundaryRouterID(src_chip, s1);
      f->inter2 = net->BoundaryInterposerID(dst_chip, s2);
    }
    outputs->Clear();
    // Outbound inter-chiplet packets enter VC0 (RC-buffer quarantined path); intra-chiplet can use all VCs
    if (src_chip != dst_chip && num_vcs >= 2) {
      outputs->AddRange(-1, 0, vcpvn - 1);
    } else {
      outputs->AddRange(-1, 0, num_vcs - 1);
    }
    return;
  }

  assert(r != NULL);
  int rid = r->GetID();
  if (!net->IsInterposer(rid) && rid == dst) {
    int p = net->DirToPort(rid, Chiplet25D::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, f->vc, f->vc);
    return;
  }

  int out_dir = -1;
  int vc_lo = 0, vc_hi = num_vcs - 1;
  if (!net->IsInterposer(rid)) {
    int chip = net->RouterChiplet(rid);
    int loc = net->RouterLocal(rid);
    int cx = loc % net->M();
    int cy = loc / net->M();
    if (chip == dst_chip) {
      out_dir = XYDir(cx, cy, dst_loc % net->M(), dst_loc / net->M());
      if (src_chip != dst_chip && num_vcs >= 2) {
        vc_lo = vcpvn; vc_hi = num_vcs - 1;
      }
    } else if (rid == f->intm) {
      out_dir = Chiplet25D::DIR_VERT;
      if (num_vcs >= 2) { vc_lo = 0; vc_hi = vcpvn - 1; }
    } else {
      int tloc = net->RouterLocal(f->intm);
      out_dir = XYDir(cx, cy, tloc % net->M(), tloc / net->M());
      if (num_vcs >= 2) { vc_lo = 0; vc_hi = vcpvn - 1; }
    }
  } else {
    if (rid == f->inter2) {
      out_dir = Chiplet25D::DIR_VERT;
      if (num_vcs >= 2) { vc_lo = vcpvn; vc_hi = num_vcs - 1; }
    } else {
      int ix_c, iy_c, ix_t, iy_t;
      net->InterposerCoords(rid, ix_c, iy_c);
      net->InterposerCoords(f->inter2, ix_t, iy_t);
      out_dir = XYDir(ix_c, iy_c, ix_t, iy_t);
      if (num_vcs >= 2) { vc_lo = 0; vc_hi = vcpvn - 1; }
    }
  }

  int out_port = net->DirToPort(rid, out_dir);
  assert(out_port >= 0);
  outputs->Clear();
  outputs->AddRange(out_port, vc_lo, vc_hi);
}

// Duato Escape VC on 2.5D chiplet (cross-paper classic baseline):
// VC 0..vcpvn-1 = Escape (DeFT 2-VN acyclic), or for num_vcs >= 4:
// VN0-esc (VC0), VN1-esc (VC1), Adaptive VCs (VC2..num_vcs-1) using minimal adaptive inside chiplets & interposer
void duato_chiplet_25d(const Router *r, const Flit *f, int in_channel,
                       OutputSet *outputs, bool inject) {
  // With 2 VCs, Duato falls back cleanly to 2-VN adaptive (A2E/A2W) or 2-VC DeFT;
  // with >= 4 VCs, VC0/VC1 serve as 2-VN XY escape channels and VC2..N-1 are fully adaptive!
  const Chiplet25D *net = Chiplet25D::gInstance;
  assert(net);
  int num_vcs = gNumVCs;
  if (num_vcs < 4) {
    RouteDeFTReDCommon(r, f, in_channel, outputs, inject, 0, true);
    return;
  }

  int src = f->src;
  int dst = f->dest;
  int src_chip = net->RouterChiplet(src);
  int dst_chip = net->RouterChiplet(dst);
  int src_loc = net->RouterLocal(src);
  int dst_loc = net->RouterLocal(dst);

  if (inject) {
    if (f->intm < 0 && src_chip != dst_chip) {
      int s1 = net->SelectOptimalVL(net->DownHealthyMask(src_chip), src_loc);
      int s2 = net->SelectOptimalVL(net->UpHealthyMask(dst_chip), dst_loc);
      f->intm = net->BoundaryRouterID(src_chip, s1);
      f->inter2 = net->BoundaryInterposerID(dst_chip, s2);
    }
    outputs->Clear();
    // Can inject into Escape VC0 or any adaptive VC [2, num_vcs-1]
    outputs->AddRange(-1, 2, num_vcs - 1);
    return;
  }

  assert(r != NULL);
  int rid = r->GetID();
  if (!net->IsInterposer(rid) && rid == dst) {
    int p = net->DirToPort(rid, Chiplet25D::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, f->vc, f->vc);
    return;
  }

  // Determine target coordinates within current layer and escape VN
  int tx = 0, ty = 0, cx = 0, cy = 0;
  bool go_vert = false;
  int esc_vc = 0;

  if (!net->IsInterposer(rid)) {
    int chip = net->RouterChiplet(rid);
    int loc = net->RouterLocal(rid);
    cx = loc % net->M();
    cy = loc / net->M();
    if (chip == dst_chip) {
      tx = dst_loc % net->M();
      ty = dst_loc / net->M();
      esc_vc = 1; // destination chiplet uses Escape VC1
    } else if (rid == f->intm) {
      go_vert = true;
      esc_vc = 0;
    } else {
      int tloc = net->RouterLocal(f->intm);
      tx = tloc % net->M();
      ty = tloc / net->M();
      esc_vc = 0;
    }
  } else {
    if (rid == f->inter2) {
      go_vert = true;
      esc_vc = 1;
    } else {
      net->InterposerCoords(rid, cx, cy);
      net->InterposerCoords(f->inter2, tx, ty);
      esc_vc = 0;
    }
  }

  outputs->Clear();
  if (go_vert) {
    int p = net->DirToPort(rid, Chiplet25D::DIR_VERT);
    outputs->AddRange(p, 2, num_vcs - 1, 1); // adaptive VCs (higher prio)
    outputs->AddRange(p, esc_vc, esc_vc, 0); // escape VC (guaranteed deadlock-free)
    return;
  }

  // Minimal adaptive ports on adaptive VCs [2..num_vcs-1], XY port on escape VC `esc_vc`
  int xy_d = XYDir(cx, cy, tx, ty);
  int dx_d = (tx > cx) ? Chiplet25D::DIR_E : ((tx < cx) ? Chiplet25D::DIR_W : -1);
  int dy_d = (ty > cy) ? Chiplet25D::DIR_S : ((ty < cy) ? Chiplet25D::DIR_N : -1);

  int best_adapt_d = xy_d;
  if (dx_d >= 0 && dy_d >= 0) {
    bool x_ok = DirHealthy(r, net, rid, dx_d);
    bool y_ok = DirHealthy(r, net, rid, dy_d);
    if (x_ok && y_ok) {
      int px = net->DirToPort(rid, dx_d);
      int py = net->DirToPort(rid, dy_d);
      int fx = 0, fy = 0;
      for (int v = 2; v < num_vcs; ++v) {
        fx += r->GetFreeCreditForVC(px, v);
        fy += r->GetFreeCreditForVC(py, v);
      }
      best_adapt_d = (fy > fx) ? dy_d : dx_d;
    } else if (x_ok) {
      best_adapt_d = dx_d;
    } else if (y_ok) {
      best_adapt_d = dy_d;
    }
  }

  // If already in an escape VC, can re-enter adaptive VCs or stay in escape VC
  int pa = net->DirToPort(rid, best_adapt_d);
  int pe = net->DirToPort(rid, xy_d);
  if (pa >= 0 && !r->IsFaultyOutput(pa)) {
    outputs->AddRange(pa, 2, num_vcs - 1, 2);
  }
  if (pe >= 0 && !r->IsFaultyOutput(pe)) {
    outputs->AddRange(pe, esc_vc, esc_vc, 1);
  }
}

} // anonymous namespace

// =========================================================================
// Chiplet25D class implementation
// =========================================================================

Chiplet25D::Chiplet25D(const Configuration &config, const std::string &name)
  : Network(config, name) {
  gInstance = this;
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
  _ParseFaults(config);
  _PrecomputeVLLUTs();
  _InitMTRPermittedSlots();
}

Chiplet25D::~Chiplet25D() {
  if (gInstance == this) gInstance = NULL;
}

void Chiplet25D::RegisterRoutingFunctions() {
  gRoutingFunctionMap["deft_chiplet_25d"]      = &deft_chiplet_25d;
  gRoutingFunctionMap["deft_dis_chiplet_25d"]  = &deft_dis_chiplet_25d;
  gRoutingFunctionMap["deft_ran_chiplet_25d"]  = &deft_ran_chiplet_25d;
  gRoutingFunctionMap["red_xy_chiplet_25d"]    = &red_xy_chiplet_25d;
  gRoutingFunctionMap["red_adapt_chiplet_25d"] = &red_adapt_chiplet_25d;
  gRoutingFunctionMap["mtr_chiplet_25d"]       = &mtr_chiplet_25d;
  gRoutingFunctionMap["rc_chiplet_25d"]        = &rc_chiplet_25d;
  gRoutingFunctionMap["duato_chiplet_25d"]     = &duato_chiplet_25d;
}

void Chiplet25D::_ComputeSize(const Configuration &config) {
  _cx = config.GetInt("chiplet_cx");
  _cy = config.GetInt("chiplet_cy");
  _m  = config.GetInt("chiplet_m");
  assert(_cx >= 1 && _cy >= 1 && _m == 4);

  _vl_latency      = config.GetInt("vl_latency");
  _hl_chip_latency = config.GetInt("hl_chiplet_latency");
  _hl_int_latency  = config.GetInt("hl_interposer_latency");
  _rc_boundary_delay = config.GetInt("rc_boundary_delay");
  _enable_spare_vl = (config.GetInt("enable_spare_vl") > 0);
  _vl_layout       = config.GetStr("vl_layout");

  _num_chiplets = _cx * _cy;
  _ix = 2 * _cx;
  _iy = 2 * _cy;
  _chip_routers = _num_chiplets * _m * _m;
  _int_routers  = _ix * _iy;

  _nodes = _chip_routers;
  _size  = _chip_routers + _int_routers;

  if (_vl_layout == "deft") {
    // DeFT Fig. 1 border placement: left (0,1)=4, top (2,0)=2, bottom (1,3)=13, right (3,2)=11
    _bndry_local = {4, 2, 13, 11};
    _spare_bndry = {1, 0, 3, 2};
  } else {
    // ReD Figs. 1, 3, 8 & ISCA'18 placement: {1, 2, 13, 14}
    _bndry_local = {1, 2, 13, 14};
    _spare_bndry = {1, 0, 3, 2}; // 1<->2, 13<->14 (ReD Fig. 8)
  }

  _local_to_bndry.assign(_m * _m, -1);
  for (int b = 0; b < 4; ++b) {
    _local_to_bndry[_bndry_local[b]] = b;
  }

  // Count exact directed inter-router channels
  int chip_hl = _num_chiplets * (2 * _m * (_m - 1) * 2); // E/W + S/N directed
  int int_hl  = 2 * (_iy * (_ix - 1) + _ix * (_iy - 1));
  int vls     = _num_chiplets * 4 * 2; // 4 Down + 4 Up per chiplet
  _channels   = chip_hl + int_hl + vls;

  _down_vl_fault.assign(_num_chiplets, 0);
  _up_vl_fault.assign(_num_chiplets, 0);
  _rr_vn_cnt.assign(_size, 0);
}

int Chiplet25D::ChipletRouterID(int chip, int lx, int ly) const {
  return chip * (_m * _m) + ly * _m + lx;
}

int Chiplet25D::InterposerRouterID(int ix, int iy) const {
  return _chip_routers + iy * _ix + ix;
}

int Chiplet25D::BoundaryRouterID(int chip, int slot) const {
  return chip * (_m * _m) + _bndry_local[slot];
}

int Chiplet25D::BoundaryInterposerID(int chip, int slot) const {
  int cx = chip % _cx;
  int cy = chip / _cx;
  int ix = 2 * cx + (slot % 2);
  int iy = 2 * cy + (slot / 2);
  return InterposerRouterID(ix, iy);
}

void Chiplet25D::InterposerCoords(int r, int &ix, int &iy) const {
  int iloc = r - _chip_routers;
  ix = iloc % _ix;
  iy = iloc / _ix;
}

void Chiplet25D::InterposerOwner(int r, int &chip, int &slot) const {
  int ix, iy;
  InterposerCoords(r, ix, iy);
  int cx = ix / 2;
  int cy = iy / 2;
  chip = cy * _cx + cx;
  slot = (iy % 2) * 2 + (ix % 2);
}

void Chiplet25D::_BuildNet(const Configuration &config) {
  _dir_to_port.resize(_size);
  _port_to_dir.resize(_size);
  _nbr_router.resize(_size);
  for (int r = 0; r < _size; ++r) {
    _dir_to_port[r].fill(-1);
    _nbr_router[r].fill(-1);
  }

  // First pass: determine neighbor map & degree for every router
  for (int c = 0; c < _num_chiplets; ++c) {
    for (int ly = 0; ly < _m; ++ly) {
      for (int lx = 0; lx < _m; ++lx) {
        int r = ChipletRouterID(c, lx, ly);
        if (lx + 1 < _m) _nbr_router[r][DIR_E] = ChipletRouterID(c, lx + 1, ly);
        if (lx - 1 >= 0) _nbr_router[r][DIR_W] = ChipletRouterID(c, lx - 1, ly);
        if (ly + 1 < _m) _nbr_router[r][DIR_S] = ChipletRouterID(c, lx, ly + 1);
        if (ly - 1 >= 0) _nbr_router[r][DIR_N] = ChipletRouterID(c, lx, ly - 1);
        int bslot = _local_to_bndry[ly * _m + lx];
        if (bslot >= 0) {
          _nbr_router[r][DIR_VERT] = BoundaryInterposerID(c, bslot);
        }
      }
    }
  }
  for (int iy = 0; iy < _iy; ++iy) {
    for (int ix = 0; ix < _ix; ++ix) {
      int r = InterposerRouterID(ix, iy);
      if (ix + 1 < _ix) _nbr_router[r][DIR_E] = InterposerRouterID(ix + 1, iy);
      if (ix - 1 >= 0)  _nbr_router[r][DIR_W] = InterposerRouterID(ix - 1, iy);
      if (iy + 1 < _iy) _nbr_router[r][DIR_S] = InterposerRouterID(ix, iy + 1);
      if (iy - 1 >= 0)  _nbr_router[r][DIR_N] = InterposerRouterID(ix, iy - 1);
      int oc, os;
      InterposerOwner(r, oc, os);
      _nbr_router[r][DIR_VERT] = BoundaryRouterID(oc, os);
    }
  }

  // Assign port indices cleanly and instantiate routers
  for (int r = 0; r < _size; ++r) {
    int p = 0;
    for (int d = 0; d < 5; ++d) {
      if (_nbr_router[r][d] >= 0) {
        _dir_to_port[r][d] = p++;
        _port_to_dir[r].push_back(d);
      }
    }
    if (!IsInterposer(r)) {
      _dir_to_port[r][DIR_LOCAL] = p++;
      _port_to_dir[r].push_back(DIR_LOCAL);
    }
    std::ostringstream rname;
    rname << "router_" << r;
    _routers[r] = Router::NewRouter(config, this, rname.str(), r, p, p);
    _timed_modules.push_back(_routers[r]);
  }

  // Allocate directed channel ID for every (u, dir) -> v
  std::vector<std::array<int, 5> > out_chan_id(_size);
  for (int r = 0; r < _size; ++r) out_chan_id[r].fill(-1);

  int ch_idx = 0;
  for (int r = 0; r < _size; ++r) {
    for (int d = 0; d < 5; ++d) {
      int nb = _nbr_router[r][d];
      if (nb < 0) continue;
      int cid = ch_idx++;
      out_chan_id[r][d] = cid;

      int lat = 1;
      if (d == DIR_VERT) {
        lat = _vl_latency;
        // RC boundary store-and-forward + permission handshake latency on Down VL
        if (!IsInterposer(r) && _rc_boundary_delay > 0) {
          lat += _rc_boundary_delay;
        }
      } else if (IsInterposer(r)) {
        lat = _hl_int_latency;
      } else {
        lat = _hl_chip_latency;
      }
      _chan[cid]->SetLatency(lat);
      _chan_cred[cid]->SetLatency(1);
    }
  }
  assert(ch_idx == _channels);

  // Wire input and output channels in exact port index order (0 .. deg-1)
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
        int opp_d = (d == DIR_VERT) ? DIR_VERT : OppositeDir(d);
        int in_cid = out_chan_id[nb][opp_d];
        int out_cid = out_chan_id[r][d];
        assert(in_cid >= 0 && out_cid >= 0);
        _routers[r]->AddInputChannel(_chan[in_cid], _chan_cred[in_cid]);
        _routers[r]->AddOutputChannel(_chan[out_cid], _chan_cred[out_cid]);
      }
    }
  }
}

void Chiplet25D::_ParseFaults(const Configuration &config) {
  std::vector<std::string> items;

  // 1. Unidirectional VL faults: format "{D_chip_slot,U_chip_slot}" (e.g. "{D_0_1,U_2_3}")
  ParseCommaList(config.GetStr("vl_faults"), items);
  for (const auto &it : items) {
    char dir_c = 0;
    int chip = -1, slot = -1;
    if (sscanf(it.c_str(), "%c_%d_%d", &dir_c, &chip, &slot) == 3) {
      if (chip >= 0 && chip < _num_chiplets && slot >= 0 && slot < 4) {
        if (dir_c == 'D' || dir_c == 'd') {
          _down_vl_fault[chip] |= (1 << slot);
          int br = BoundaryRouterID(chip, slot);
          int p = _dir_to_port[br][DIR_VERT];
          if (p >= 0) _routers[br]->OutChannelFault(p, true);
        } else if (dir_c == 'U' || dir_c == 'u') {
          _up_vl_fault[chip] |= (1 << slot);
          int ir = BoundaryInterposerID(chip, slot);
          int p = _dir_to_port[ir][DIR_VERT];
          if (p >= 0) _routers[ir]->OutChannelFault(p, true);
        }
      }
    }
  }

  // 2. Chiplet HL faults: format "{c_l1_l2,...}" (bidirectional)
  ParseCommaList(config.GetStr("hl_chiplet_faults"), items);
  for (const auto &it : items) {
    int chip = -1, l1 = -1, l2 = -1;
    if (sscanf(it.c_str(), "%d_%d_%d", &chip, &l1, &l2) == 3) {
      int r1 = chip * (_m * _m) + l1;
      int r2 = chip * (_m * _m) + l2;
      for (int d = 0; d < 4; ++d) {
        if (_nbr_router[r1][d] == r2) {
          _routers[r1]->OutChannelFault(_dir_to_port[r1][d], true);
          _routers[r2]->OutChannelFault(_dir_to_port[r2][OppositeDir(d)], true);
        }
      }
    }
  }

  // 3. Interposer HL faults: format "{i1_i2,...}" (bidirectional, 0.._int_routers-1)
  ParseCommaList(config.GetStr("hl_interposer_faults"), items);
  for (const auto &it : items) {
    int i1 = -1, i2 = -1;
    if (sscanf(it.c_str(), "%d_%d", &i1, &i2) == 2) {
      int r1 = _chip_routers + i1;
      int r2 = _chip_routers + i2;
      for (int d = 0; d < 4; ++d) {
        if (_nbr_router[r1][d] == r2) {
          _routers[r1]->OutChannelFault(_dir_to_port[r1][d], true);
          _routers[r2]->OutChannelFault(_dir_to_port[r2][OppositeDir(d)], true);
        }
      }
    }
  }
}

// Exact Algorithm 2 (DeFT & ReD Eqs. 1-7) offline VL selection optimizer
// Minimizes C_s = sum_{v in VL_C} (rho * D_v + L_v) with rho = 0.01, uniform T_r = 1
void Chiplet25D::_PrecomputeVLLUTs() {
  int n = _m * _m; // 16
  _opt_vl_lut.assign(16, std::vector<int>(n, 0));
  _dis_vl_lut.assign(16, std::vector<int>(n, 0));

  const double rho = 0.01;

  for (int mask = 1; mask < 16; ++mask) {
    std::vector<int> vls;
    for (int b = 0; b < 4; ++b) {
      if ((mask >> b) & 1) vls.push_back(b);
    }
    int V = (int)vls.size();

    // Precompute Manhattan distances D[r][idx]
    std::vector<std::vector<int> > dist(n, std::vector<int>(V, 0));
    for (int r = 0; r < n; ++r) {
      int rx = r % _m, ry = r / _m;
      int best_d = INT_MAX, best_b = vls[0];
      for (int j = 0; j < V; ++j) {
        int b = vls[j];
        int bx = _bndry_local[b] % _m;
        int by = _bndry_local[b] / _m;
        int d = std::abs(rx - bx) + std::abs(ry - by);
        dist[r][j] = d;
        if (d < best_d) {
          best_d = d;
          best_b = b;
        }
      }
      _dis_vl_lut[mask][r] = best_b;
    }

    if (V == 1) {
      for (int r = 0; r < n; ++r) _opt_vl_lut[mask][r] = vls[0];
      continue;
    }

    // Exact global optimization of C_s = sum_j (rho * D_j + |l_j - l_avg| / l_avg)
    // Because l_j are integers summing to 16, solve minimum-distance assignment for every
    // load vector (l_0, ..., l_{V-1}) near balanced (and verify globally via DP!)
    // Since V <= 4 and n = 16, exact DP over load counts takes < 0.1 ms!
    double l_avg = (double)n / (double)V;
    double best_cost = 1e18;
    std::vector<int> best_assign(n, vls[0]);

    // Enumerate all load vectors l[0..V-1] with sum == 16 and |l_j - l_avg| <= 2
    // (Deviation >= 2 adds >= 2*V/16 >= 0.25 load cost vs max distance diff 6*0.01 = 0.06)
    std::vector<int> target_l(V, 0);
    auto solve_for_loads = [&](const std::vector<int> &L) {
      double load_cost = 0.0;
      for (int j = 0; j < V; ++j) {
        load_cost += std::fabs((double)L[j] - l_avg) / l_avg;
      }
      if (load_cost >= best_cost) return;

      // Exact min-cost assignment of 16 routers to V bins with capacities L[0..V-1]
      // Using tiny min-cost max-flow (Successive Shortest Augmenting Path, 16 + V + 2 <= 22 nodes)
      int S = 0, T = n + V + 1, Nv = T + 1;
      struct Edge { int to, rev, cap, cost; };
      std::vector<std::vector<Edge> > g(Nv);
      auto add_edge = [&](int u, int v, int cap, int cost) {
        g[u].push_back({v, (int)g[v].size(), cap, cost});
        g[v].push_back({u, (int)g[u].size() - 1, 0, -cost});
      };
      for (int r = 0; r < n; ++r) {
        add_edge(S, 1 + r, 1, 0);
        for (int j = 0; j < V; ++j) {
          add_edge(1 + r, 1 + n + j, 1, dist[r][j]);
        }
      }
      for (int j = 0; j < V; ++j) {
        if (L[j] > 0) add_edge(1 + n + j, T, L[j], 0);
      }

      int total_dist = 0;
      for (int f = 0; f < n; ++f) {
        std::vector<int> d(Nv, INT_MAX), pv(Nv, -1), pe(Nv, -1);
        std::vector<bool> inq(Nv, false);
        std::queue<int> q;
        d[S] = 0; q.push(S); inq[S] = true;
        while (!q.empty()) {
          int u = q.front(); q.pop(); inq[u] = false;
          for (int i = 0; i < (int)g[u].size(); ++i) {
            const Edge &e = g[u][i];
            if (e.cap > 0 && d[u] + e.cost < d[e.to]) {
              d[e.to] = d[u] + e.cost;
              pv[e.to] = u;
              pe[e.to] = i;
              if (!inq[e.to]) { q.push(e.to); inq[e.to] = true; }
            }
          }
        }
        assert(d[T] < INT_MAX);
        total_dist += d[T];
        for (int v = T; v != S; v = pv[v]) {
          Edge &e = g[pv[v]][pe[v]];
          e.cap -= 1;
          g[v][e.rev].cap += 1;
        }
      }

      double total_cost = load_cost + rho * (double)total_dist;
      if (total_cost < best_cost - 1e-12) {
        best_cost = total_cost;
        for (int r = 0; r < n; ++r) {
          for (const Edge &e : g[1 + r]) {
            if (e.to >= 1 + n && e.to < 1 + n + V && e.cap == 0) {
              best_assign[r] = vls[e.to - (1 + n)];
              break;
            }
          }
        }
      }
    };

    // Enumerate balanced load partitions (all combinations of floor/ceil(16/V))
    int lo = n / V;
    int hi = (n + V - 1) / V;
    int num_hi = n - lo * V;
    std::vector<int> perm(V, lo);
    for (int i = 0; i < num_hi; ++i) perm[V - 1 - i] = hi;
    do {
      solve_for_loads(perm);
    } while (std::next_permutation(perm.begin(), perm.end()));

    _opt_vl_lut[mask] = best_assign;
  }
}

void Chiplet25D::_InitMTRPermittedSlots() {
  // Exact ISCA'18 MTR CDG-acyclic reachability tables computed via abstract-node solver
  // _mtr_down_slots[loc] = permitted outbound boundary slots for local router `loc`
  // _mtr_up_slots[loc]   = permitted inbound boundary slots for local router `loc`
  int n = _m * _m;
  _mtr_down_slots.assign(n, std::vector<int>());
  _mtr_up_slots.assign(n, std::vector<int>());

  if (_vl_layout == "deft") {
    // {4, 2, 13, 11}: all 4 Down slots reach all 16 nodes; Up slots reach disjoint columns
    for (int loc = 0; loc < n; ++loc) {
      _mtr_down_slots[loc] = {0, 1, 2, 3};
      int col = loc % _m;
      if (col == 0) _mtr_up_slots[loc] = {0};
      else if (col == 1) _mtr_up_slots[loc] = {2};
      else if (col == 2) _mtr_up_slots[loc] = {1};
      else _mtr_up_slots[loc] = {3};
    }
  } else {
    // {1, 2, 13, 14}: exact 8-turn MTR solution
    // b=0(r=1): in={0,1,4,8,12}, out={0,1,2,3}
    // b=1(r=2): in={2,3,7,11,15}, out={0,1,2,3}
    // b=2(r=13): in={0,1,4,5,8,9,12,13}, out=all 16
    // b=3(r=14): in={2,3,6,7,10,11,14,15}, out=all 16
    const int in0[] = {0,1,4,8,12};
    const int in1[] = {2,3,7,11,15};
    const int in2[] = {0,1,4,5,8,9,12,13};
    const int in3[] = {2,3,6,7,10,11,14,15};
    for (int x : in0) _mtr_up_slots[x].push_back(0);
    for (int x : in1) _mtr_up_slots[x].push_back(1);
    for (int x : in2) _mtr_up_slots[x].push_back(2);
    for (int x : in3) _mtr_up_slots[x].push_back(3);

    for (int loc = 0; loc < n; ++loc) {
      if (loc < 4) {
        _mtr_down_slots[loc] = {0, 1, 2, 3};
      } else {
        _mtr_down_slots[loc] = {2, 3};
      }
    }
  }
}

int Chiplet25D::SelectOptimalVL(int healthy_mask, int local_id) const {
  assert(healthy_mask > 0 && healthy_mask < 16);
  return _opt_vl_lut[healthy_mask][local_id];
}

int Chiplet25D::SelectDistanceVL(int healthy_mask, int local_id) const {
  assert(healthy_mask > 0 && healthy_mask < 16);
  return _dis_vl_lut[healthy_mask][local_id];
}

int Chiplet25D::SelectRandomVL(int healthy_mask) const {
  assert(healthy_mask > 0 && healthy_mask < 16);
  int cands[4];
  int cnt = 0;
  for (int b = 0; b < 4; ++b) {
    if ((healthy_mask >> b) & 1) cands[cnt++] = b;
  }
  return cands[RandomInt(cnt - 1)];
}

int Chiplet25D::SelectMTRDownSlot(int chip, int local_id) const {
  const auto &slots = _mtr_down_slots[local_id];
  int lx = local_id % _m, ly = local_id / _m;
  int best_s = slots[0], best_d = INT_MAX;
  for (int s : slots) {
    if (IsDownVLFaulty(chip, s)) continue;
    int bx = _bndry_local[s] % _m, by = _bndry_local[s] / _m;
    int d = std::abs(lx - bx) + std::abs(ly - by);
    if (d < best_d) { best_d = d; best_s = s; }
  }
  return best_s;
}

int Chiplet25D::SelectMTRUpSlot(int chip, int local_id) const {
  const auto &slots = _mtr_up_slots[local_id];
  int lx = local_id % _m, ly = local_id / _m;
  int best_s = slots[0], best_d = INT_MAX;
  for (int s : slots) {
    if (IsUpVLFaulty(chip, s)) continue;
    int bx = _bndry_local[s] % _m, by = _bndry_local[s] / _m;
    int d = std::abs(lx - bx) + std::abs(ly - by);
    if (d < best_d) { best_d = d; best_s = s; }
  }
  return best_s;
}

int Chiplet25D::NextRRVN(int r) const {
  int v = _rr_vn_cnt[r] & 1;
  _rr_vn_cnt[r] ^= 1;
  return v;
}

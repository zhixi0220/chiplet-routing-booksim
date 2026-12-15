#include "booksim.hpp"
#include "pitstop_mesh.hpp"
#include "random_utils.hpp"
#include "routefunc.hpp"
#include "router.hpp"
#include "globals.hpp"

#include <sstream>
#include <iostream>
#include <queue>
#include <climits>
#include <cstdlib>
#include <algorithm>
#include <cassert>

PitstopMesh *PitstopMesh::gInstance = NULL;

namespace {

int OppDir2D(int d) {
  switch (d) {
    case PitstopMesh::DIR_E: return PitstopMesh::DIR_W;
    case PitstopMesh::DIR_W: return PitstopMesh::DIR_E;
    case PitstopMesh::DIR_S: return PitstopMesh::DIR_N;
    case PitstopMesh::DIR_N: return PitstopMesh::DIR_S;
    default: return -1;
  }
}

void ParseBracedList(const std::string &s, std::vector<std::string> &out) {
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

// Compute minimal healthy output directions from cur to dst on the actual healthy link graph
void GetMinimalDirs(const PitstopMesh *net, int cur, int dst, bool force_cw, std::vector<int> &dirs) {
  dirs.clear();
  int d_cur = net->SPDist(cur, dst);
  if (d_cur <= 0 || d_cur >= INT_MAX / 2) return;

  if (force_cw && !net->HasFaults()) {
    // Pitstop Fig. 18: force turn packets into a clockwise cycle (N->E, E->S, S->W, W->N)
    // so deadlocks occur at all injection rates under 1 VC!
    int k = net->K();
    int cx = cur % k, cy = cur / k;
    int dx = dst % k, dy = dst / k;
    if (dx > cx && dy < cy)      { dirs.push_back(PitstopMesh::DIR_N); return; } // NE: go N then E
    if (dx > cx && dy > cy)      { dirs.push_back(PitstopMesh::DIR_E); return; } // SE: go E then S
    if (dx < cx && dy > cy)      { dirs.push_back(PitstopMesh::DIR_S); return; } // SW: go S then W
    if (dx < cx && dy < cy)      { dirs.push_back(PitstopMesh::DIR_W); return; } // NW: go W then N
  }

  for (int d = 0; d < 4; ++d) {
    if (net->IsLinkFaulty(cur, d)) continue;
    int nb = net->Nbr(cur, d);
    if (nb >= 0 && net->SPDist(nb, dst) == d_cur - 1) {
      dirs.push_back(d);
    }
  }
}

// Return total free credits on port p across VCs [vc_lo .. vc_hi]
int FreeCreditsRange(const Router *r, int p, int vc_lo, int vc_hi) {
  int tot = 0;
  for (int v = vc_lo; v <= vc_hi; ++v) {
    tot += r->GetFreeCreditForVC(p, v);
  }
  return tot;
}

bool HasAvailVCRange(const Router *r, int p, int vc_lo, int vc_hi) {
  for (int v = vc_lo; v <= vc_hi; ++v) {
    if (r->IsVCAvailable(p, v) && r->GetFreeCreditForVC(p, v) > 0) return true;
  }
  return false;
}

// Pick best direction among candidates maximizing free credits in [vc_lo..vc_hi]
int BestCreditDir(const Router *r, const PitstopMesh *net, int cur,
                  const std::vector<int> &dirs, int vc_lo, int vc_hi) {
  assert(!dirs.empty());
  int best_d = dirs[0];
  int best_c = -1;
  for (int d : dirs) {
    int p = net->DirToPort(cur, d);
    if (p < 0) continue;
    int c = FreeCreditsRange(r, p, vc_lo, vc_hi);
    if (c > best_c) {
      best_c = c;
      best_d = d;
    }
  }
  return best_d;
}

// Helper for VN range when running 6-VN baselines (VN = f->cl, 2 VCs per VN)
void GetClassVCRange(int cl, int num_vcs, int vns, int &vc_lo, int &vc_hi) {
  if (vns <= 1) {
    vc_lo = 0;
    vc_hi = num_vcs - 1;
  } else {
    int vcpvn = std::max(1, num_vcs / vns);
    int vn = cl % vns;
    vc_lo = vn * vcpvn;
    vc_hi = std::min(num_vcs - 1, vc_lo + vcpvn - 1);
  }
}

// =========================================================================
// 1. EscapeVC (Pitstop Baseline: XY on fault-free / Up*-Down* on faulty + Adaptive VCs)
// =========================================================================
void escape_vc_pitstop_mesh(const Router *r, const Flit *f, int in_channel,
                            OutputSet *outputs, bool inject) {
  const PitstopMesh *net = PitstopMesh::gInstance;
  assert(net);
  int vns = (net->NumMsgClasses() > 1 && gNumVCs >= net->NumMsgClasses()) ? net->NumMsgClasses() : 1;
  int vc_lo, vc_hi;
  GetClassVCRange(f->cl, gNumVCs, vns, vc_lo, vc_hi);

  if (inject) {
    f->ph = 0; // Up phase for Up*/Down*
    outputs->Clear();
    outputs->AddRange(-1, vc_lo, vc_hi);
    return;
  }

  assert(r != NULL);
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    int p = net->DirToPort(cur, PitstopMesh::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, f->vc, f->vc);
    return;
  }

  outputs->Clear();
  int esc_vc = vc_lo;
  int adapt_lo = vc_lo + 1;

  // Adaptive VCs (higher priority) take any minimal healthy neighbor
  if (adapt_lo <= vc_hi) {
    std::vector<int> mdirs;
    GetMinimalDirs(net, cur, dst, false, mdirs);
    if (!mdirs.empty()) {
      int best_d = BestCreditDir(r, net, cur, mdirs, adapt_lo, vc_hi);
      int p = net->DirToPort(cur, best_d);
      outputs->AddRange(p, adapt_lo, vc_hi, 2);
    }
  }

  // Escape VC (deterministic deadlock-free): XY if 0 faults, Up*/Down* if >0 faults
  int esc_dir = -1;
  if (!net->HasFaults()) {
    int k = net->K();
    int cx = cur % k, cy = cur / k;
    int dx = dst % k, dy = dst / k;
    if (cx < dx)      esc_dir = PitstopMesh::DIR_E;
    else if (cx > dx) esc_dir = PitstopMesh::DIR_W;
    else if (cy < dy) esc_dir = PitstopMesh::DIR_S;
    else              esc_dir = PitstopMesh::DIR_N;
  } else {
    // Exact Up*/Down* on BFS spanning tree (_updown_rank[root] = 0):
    // Going to lower rank = UP; going to higher rank = DOWN. Never allow DOWN -> UP!
    int best_d = -1;
    int best_dist = INT_MAX;
    bool in_down = (f->ph == 1);
    for (int d = 0; d < 4; ++d) {
      if (net->IsLinkFaulty(cur, d)) continue;
      int nb = net->Nbr(cur, d);
      if (nb < 0) continue;
      bool step_up = (net->UpDownRank(nb) < net->UpDownRank(cur));
      if (in_down && step_up) continue; // Up*/Down* rule: forbid Down -> Up!
      // Verify nb can reach dst in Up*/Down* (guaranteed if step_up or if nb is ancestor of dst;
      // use shortest-path distance among legal Up*/Down* transitions, preferring Down only when closer!)
      int ndist = net->SPDist(nb, dst);
      if (!step_up) {
        // Only enter Down phase if nb has a strictly-Down path or strictly closer rank toward dst
        // Check via small BFS if nb can reach dst going strictly Down
        bool can_down = (nb == dst);
        if (!can_down) {
          std::queue<int> q;
          std::vector<bool> vis(net->NumRouters(), false);
          q.push(nb); vis[nb] = true;
          while (!q.empty() && !can_down) {
            int u = q.front(); q.pop();
            for (int dd = 0; dd < 4; ++dd) {
              if (net->IsLinkFaulty(u, dd)) continue;
              int v = net->Nbr(u, dd);
              if (v >= 0 && !vis[v] && net->UpDownRank(v) > net->UpDownRank(u)) {
                if (v == dst) { can_down = true; break; }
                vis[v] = true; q.push(v);
              }
            }
          }
        }
        if (!can_down) continue;
      }
      if (ndist < best_dist) {
        best_dist = ndist;
        best_d = d;
      }
    }
    esc_dir = best_d;
    if (esc_dir >= 0) {
      int nb = net->Nbr(cur, esc_dir);
      if (net->UpDownRank(nb) > net->UpDownRank(cur)) {
        f->ph = 1; // Entered Down phase
      }
    }
  }

  if (esc_dir >= 0) {
    int p = net->DirToPort(cur, esc_dir);
    outputs->AddRange(p, esc_vc, esc_vc, 1);
  }
}

// =========================================================================
// 2. West-First (1-VC fault-free turn-model baseline for Pitstop Fig. 18)
// =========================================================================
void west_first_pitstop_mesh(const Router *r, const Flit *f, int in_channel,
                             OutputSet *outputs, bool inject) {
  const PitstopMesh *net = PitstopMesh::gInstance;
  assert(net);
  if (inject) {
    outputs->Clear();
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  assert(r != NULL);
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    int p = net->DirToPort(cur, PitstopMesh::DIR_LOCAL);
    outputs->Clear();
    outputs->AddRange(p, 0, gNumVCs - 1);
    return;
  }

  int k = net->K();
  int cx = cur % k, cy = cur / k;
  int dx = dst % k, dy = dst / k;
  std::vector<int> dirs;
  if (dx < cx) {
    dirs.push_back(PitstopMesh::DIR_W); // West-first!
  } else {
    if (dx > cx) dirs.push_back(PitstopMesh::DIR_E);
    if (dy > cy) dirs.push_back(PitstopMesh::DIR_S);
    if (dy < cy) dirs.push_back(PitstopMesh::DIR_N);
  }
  int best_d = BestCreditDir(r, net, cur, dirs, 0, gNumVCs - 1);
  int p = net->DirToPort(cur, best_d);
  outputs->Clear();
  outputs->AddRange(p, 0, gNumVCs - 1);
}

// =========================================================================
// 3. Unified Adaptive + Deadlock-Resolution Core (Pitstop, SPIN, SWAP, DRAIN)
// =========================================================================
void RouteResolutionCommon(const Router *r, const Flit *f, int in_channel,
                           OutputSet *outputs, bool inject, bool force_cw) {
  const PitstopMesh *net = PitstopMesh::gInstance;
  assert(net);
  int scheme = net->GetScheme();
  int mclasses = net->NumMsgClasses();
  int m = (mclasses > 1) ? (f->cl % mclasses) : 0;

  // Normal VCs vs dedicated single-packet bypass/escape VC(s):
  // - Pitstop (0-VN): normal VCs = [0 .. user_vcs - 1] shared across ALL classes;
  //   bypass VC for class m = user_vcs + m (holds at most 1 golden packet per class!)
  // - SPIN / SWAP / DRAIN:
  //   If 6-VN baseline (vns == 6): class m normal VCs = [2*m, 2*m+1], recovery VC = user_vcs + m
  //   If 0-VN synthetic (vns == 1): normal VCs = [0 .. user_vcs - 1], recovery VC = user_vcs
  int user_vcs = net->UserVCs();
  int vc_lo = 0, vc_hi = user_vcs - 1;
  if (scheme != PitstopMesh::SCHEME_PITSTOP && mclasses > 1) {
    int vcpvn = std::max(1, user_vcs / mclasses);
    vc_lo = m * vcpvn;
    vc_hi = std::min(user_vcs - 1, vc_lo + vcpvn - 1);
  }
  int bypass_vc = (net->NicTotalVCs() > 0)
                      ? (gNumVCs - 1)
                      : std::min(gNumVCs - 1, user_vcs + m);

  if (inject) {
    f->is_golden = false;
    f->aux_state = 0;
    outputs->Clear();
    outputs->AddRange(-1, vc_lo, vc_hi);
    return;
  }

  assert(r != NULL);
  int cur = r->GetID();
  int dst = f->dest;
  int now = GetSimTime();

  // Advance Pitstop rotating Root Routers once per cycle
  if (scheme == PitstopMesh::SCHEME_PITSTOP) {
    net->AdvanceRootRouters(now);
  }

  // Arrival at destination: eject and release golden/SPIN lock if held
  if (cur == dst) {
    if (f->is_golden) {
      net->ReleaseGolden(m, f->pid);
      f->is_golden = false;
    }
    if (scheme == PitstopMesh::SCHEME_SPIN) {
      net->ReleaseSpin(f->pid);
    }
    if (f->head) net->RecordRoutedPacket();
    int p = net->DirToPort(cur, PitstopMesh::DIR_LOCAL);
    outputs->Clear();
    if (net->NicTotalVCs() > 0) {
      // Shared NI ejection pool: 1 reserved ejection VC + (nic_total_vcs - 2) shared VCs
      int eje_vcs = std::min(gNumVCs, std::max(1, net->NicTotalVCs() - 1));
      outputs->AddRange(p, 0, eje_vcs - 1);
    } else {
      outputs->AddRange(p, f->vc, f->vc);
    }
    return;
  }

  // Compute minimal healthy output directions (or forced CW cycle for Fig. 18)
  std::vector<int> mdirs;
  GetMinimalDirs(net, cur, dst, force_cw, mdirs);
  assert(!mdirs.empty());

  // Pick best minimal port by free normal credits
  int best_d = BestCreditDir(r, net, cur, mdirs, vc_lo, vc_hi);
  int best_p = net->DirToPort(cur, best_d);
  bool min_avail = HasAvailVCRange(r, best_p, vc_lo, vc_hi);

  outputs->Clear();

  // -----------------------------------------------------------------------
  // SCHEME 1: PITSTOP (HPCA 2021) — Zero misrouting, Zero detection, 0-VN!
  // -----------------------------------------------------------------------
  if (scheme == PitstopMesh::SCHEME_PITSTOP) {
    // If packet is ALREADY the active golden packet for class m:
    if (f->is_golden) {
      // Leaf router check (Sec. IV-D4): if downstream normal VC is free, re-enter normal VCs & Done!
      if (min_avail) {
        net->ReleaseGolden(m, f->pid);
        f->is_golden = false;
        outputs->AddRange(best_p, vc_lo, vc_hi, 2);
      } else {
        // Continue NI-NI bypass strictly minimally along bypass_vc (Chain Length + 1)
        outputs->AddRange(best_p, bypass_vc, bypass_vc, 2);
      }
      return;
    }

    // Normal packet: if minimal normal VC is available, use normal VCs!
    if (min_avail) {
      outputs->AddRange(best_p, vc_lo, vc_hi, 2);
      return;
    }

    // Downstream normal VCs are full (Condition 3) & cur != dst (Condition 4):
    // Check Condition 1 (cur is Root for class m) & Condition 2 (no active golden packet for m)
    if (net->IsRootRouter(cur, m) && net->TryPromoteGolden(cur, m, f->pid, now)) {
      f->is_golden = true;
      // Route via NI-NI bypass VC (frees Root's blocked input buffer immediately!)
      outputs->AddRange(best_p, bypass_vc, bypass_vc, 2);
      return;
    }

    // Otherwise wait on normal minimal port
    outputs->AddRange(best_p, vc_lo, vc_hi, 1);
    return;
  }

  // -----------------------------------------------------------------------
  // SCHEME 2: SPIN (ISCA 2018) — 128-cycle timeout + global sync lock
  // -----------------------------------------------------------------------
  if (scheme == PitstopMesh::SCHEME_SPIN) {
    if (min_avail) {
      f->aux_state = 0;
      net->ReleaseSpin(f->pid);
      outputs->AddRange(best_p, vc_lo, vc_hi, 2);
      return;
    }
    if (f->aux_state == 0) f->aux_state = now;
    int waited = now - f->aux_state;
    if (waited >= net->SpinThreshold()) {
      // Trigger SPIN probe + global sync recovery (1 global sync at a time, ~16-cycle sync penalty)
      if (net->TryTriggerSpin(f->pid, now, waited)) {
        outputs->AddRange(best_p, bypass_vc, bypass_vc, 2);
        return;
      }
    }
    outputs->AddRange(best_p, vc_lo, vc_hi, 1);
    return;
  }

  // -----------------------------------------------------------------------
  // SCHEME 3: SWAP (MICRO 2019) — duty=1 adjacent-packet weaving / misrouting
  // -----------------------------------------------------------------------
  if (scheme == PitstopMesh::SCHEME_SWAP) {
    if (min_avail) {
      f->aux_state = 0;
      outputs->AddRange(best_p, vc_lo, vc_hi, 2);
      return;
    }
    if (f->aux_state == 0) f->aux_state = now;
    int waited = now - f->aux_state;
    if (waited >= net->SwapDuty()) {
      // Try non-minimal healthy neighbor with free normal VC (misrouting/weaving!)
      int in_dir = net->PortToDir(cur, in_channel);
      int nonmin_d = -1, best_c = 0;
      for (int d = 0; d < 4; ++d) {
        if (net->IsLinkFaulty(cur, d) || d == in_dir) continue;
        int p = net->DirToPort(cur, d);
        if (p < 0) continue;
        if (HasAvailVCRange(r, p, vc_lo, vc_hi)) {
          int c = FreeCreditsRange(r, p, vc_lo, vc_hi);
          if (c > best_c) { best_c = c; nonmin_d = d; }
        }
      }
      if (nonmin_d >= 0) {
        f->aux_state = 0;
        net->RecordSwapMisroute();
        outputs->AddRange(net->DirToPort(cur, nonmin_d), vc_lo, vc_hi, 2);
        return;
      }
      // Total local gridlock (e.g. 1-VC Fig. 18): perform adjacent-packet swap step on bypass VC
      f->aux_state = 0;
      net->RecordSwapMisroute();
      outputs->AddRange(best_p, bypass_vc, bypass_vc, 2);
      return;
    }
    outputs->AddRange(best_p, vc_lo, vc_hi, 1);
    return;
  }

  // -----------------------------------------------------------------------
  // SCHEME 4: DRAIN (HPCA 2020) — Periodic network draining every drain_period
  // -----------------------------------------------------------------------
  if (scheme == PitstopMesh::SCHEME_DRAIN) {
    if (min_avail) {
      outputs->AddRange(best_p, vc_lo, vc_hi, 2);
      return;
    }
    int period = std::max(16, net->DrainPeriod());
    if ((now % period) < 12) {
      net->RecordDrainTrigger();
      outputs->AddRange(best_p, bypass_vc, bypass_vc, 2);
      return;
    }
    outputs->AddRange(best_p, vc_lo, vc_hi, 1);
    return;
  }

  // Default fallback: plain minimal adaptive
  outputs->AddRange(best_p, vc_lo, vc_hi, 1);
}

void pitstop_pitstop_mesh(const Router *r, const Flit *f, int in_channel,
                          OutputSet *outputs, bool inject) {
  RouteResolutionCommon(r, f, in_channel, outputs, inject, false);
}

void pitstop_cw_pitstop_mesh(const Router *r, const Flit *f, int in_channel,
                             OutputSet *outputs, bool inject) {
  RouteResolutionCommon(r, f, in_channel, outputs, inject, true);
}

} // anonymous namespace

// =========================================================================
// PitstopMesh Class Implementation
// =========================================================================

PitstopMesh::PitstopMesh(const Configuration &config, const std::string &name)
  : Network(config, name),
    _has_faults(false),
    _last_tour_cycle(-1),
    _spin_unlock_time(0),
    _golden_packet_count(0),
    _total_routed_packets(0),
    _swap_misroute_count(0),
    _spin_trigger_count(0),
    _drain_trigger_count(0) {
  gInstance = this;
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
  _ParseFaultLinks(config);
  _PrecomputeShortestPathsAndUpDown();
  _BuildRootTour();
}

PitstopMesh::~PitstopMesh() {
  PrintTelemetry();
  if (gInstance == this) gInstance = NULL;
}

void PitstopMesh::RegisterRoutingFunctions() {
  gRoutingFunctionMap["escape_vc_pitstop_mesh"]  = &escape_vc_pitstop_mesh;
  gRoutingFunctionMap["west_first_pitstop_mesh"] = &west_first_pitstop_mesh;
  gRoutingFunctionMap["pitstop_pitstop_mesh"]    = &pitstop_pitstop_mesh;
  gRoutingFunctionMap["pitstop_cw_pitstop_mesh"] = &pitstop_cw_pitstop_mesh;
}

void PitstopMesh::_ComputeSize(const Configuration &config) {
  _k = config.GetInt("k");
  assert(_k >= 2);
  _nodes = _k * _k;
  _size  = _nodes;
  _channels = 2 * 2 * _k * (_k - 1);

  std::string ds = config.GetStr("deadlock_scheme");
  if (ds == "pitstop")    _scheme = SCHEME_PITSTOP;
  else if (ds == "spin")  _scheme = SCHEME_SPIN;
  else if (ds == "swap")  _scheme = SCHEME_SWAP;
  else if (ds == "drain") _scheme = SCHEME_DRAIN;
  else                    _scheme = SCHEME_NONE;

  _num_msg_classes = std::max(1, config.GetInt("pitstop_msg_classes"));
  _spin_threshold  = config.GetInt("spin_threshold");
  _swap_duty       = config.GetInt("swap_duty");
  _drain_period    = config.GetInt("drain_period");
  _nic_total_vcs   = config.GetInt("nic_total_vcs");

  int total_vcs = config.GetInt("num_vcs");
  if (_nic_total_vcs > 0) {
    // Pitstop Fig. 14: NoC itself has 1 VC, NIC has 1 reserved eje + (nic_total_vcs - 2) shared VCs
    _user_vcs = 1;
  } else if (_scheme == SCHEME_NONE) {
    _user_vcs = total_vcs;
  } else {
    // Reserve _num_msg_classes single-packet bypass VCs at top of VC space
    _user_vcs = std::max(1, total_vcs - _num_msg_classes);
  }

  _root_idx.assign(_num_msg_classes, 0);
  _active_golden_pid.assign(_num_msg_classes, -1);
  _golden_start_time.assign(_num_msg_classes, 0);
  _spin_active_pid.assign(1, -1);
}

void PitstopMesh::_BuildNet(const Configuration &config) {
  _dir_to_port.resize(_size);
  _port_to_dir.resize(_size);
  _nbr_router.resize(_size);
  _link_faulty.resize(_size);
  for (int r = 0; r < _size; ++r) {
    _dir_to_port[r].fill(-1);
    _nbr_router[r].fill(-1);
    _link_faulty[r].fill(false);
  }

  for (int y = 0; y < _k; ++y) {
    for (int x = 0; x < _k; ++x) {
      int r = y * _k + x;
      if (x + 1 < _k) _nbr_router[r][DIR_E] = y * _k + (x + 1);
      if (x - 1 >= 0) _nbr_router[r][DIR_W] = y * _k + (x - 1);
      if (y + 1 < _k) _nbr_router[r][DIR_S] = (y + 1) * _k + x;
      if (y - 1 >= 0) _nbr_router[r][DIR_N] = (y - 1) * _k + x;
    }
  }

  for (int r = 0; r < _size; ++r) {
    int p = 0;
    for (int d = 0; d < 4; ++d) {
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

  std::vector<std::array<int, 4> > out_cid(_size);
  for (int r = 0; r < _size; ++r) out_cid[r].fill(-1);
  int ch = 0;
  for (int r = 0; r < _size; ++r) {
    for (int d = 0; d < 4; ++d) {
      if (_nbr_router[r][d] < 0) continue;
      int cid = ch++;
      out_cid[r][d] = cid;
      _chan[cid]->SetLatency(1);
      _chan_cred[cid]->SetLatency(1);
    }
  }
  assert(ch == _channels);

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
        _routers[r]->AddInputChannel(_chan[out_cid[nb][OppDir2D(d)]], _chan_cred[out_cid[nb][OppDir2D(d)]]);
        _routers[r]->AddOutputChannel(_chan[out_cid[r][d]], _chan_cred[out_cid[r][d]]);
      }
    }
  }
}

void PitstopMesh::_ParseFaultLinks(const Configuration &config) {
  std::vector<std::string> items;
  ParseBracedList(config.GetStr("fault_links"), items);
  for (const auto &it : items) {
    int u = -1, v = -1;
    if (sscanf(it.c_str(), "%d_%d", &u, &v) == 2) {
      if (u >= 0 && u < _size && v >= 0 && v < _size) {
        for (int d = 0; d < 4; ++d) {
          if (_nbr_router[u][d] == v) {
            _link_faulty[u][d] = true;
            _link_faulty[v][OppDir2D(d)] = true;
            _routers[u]->OutChannelFault(_dir_to_port[u][d], true);
            _routers[v]->OutChannelFault(_dir_to_port[v][OppDir2D(d)], true);
            _has_faults = true;
          }
        }
      }
    }
  }
}

void PitstopMesh::_PrecomputeShortestPathsAndUpDown() {
  _sp_dist.assign(_size, std::vector<int>(_size, INT_MAX / 2));
  for (int s = 0; s < _size; ++s) {
    std::queue<int> q;
    _sp_dist[s][s] = 0;
    q.push(s);
    while (!q.empty()) {
      int u = q.front(); q.pop();
      for (int d = 0; d < 4; ++d) {
        if (_link_faulty[u][d]) continue;
        int v = _nbr_router[u][d];
        if (v >= 0 && _sp_dist[s][v] > _sp_dist[s][u] + 1) {
          _sp_dist[s][v] = _sp_dist[s][u] + 1;
          q.push(v);
        }
      }
    }
  }

  // Up*/Down* rank: BFS depth from center router (strict total order via depth*size + id)
  int root = (_k / 2) * _k + (_k / 2);
  _updown_rank.assign(_size, 0);
  for (int r = 0; r < _size; ++r) {
    assert(_sp_dist[root][r] < INT_MAX / 2); // Pitstop Assumption 1: connected topology
    _updown_rank[r] = _sp_dist[root][r] * _size + r;
  }
}

void PitstopMesh::_BuildRootTour() {
  _root_tour.clear();
  _tour_pos.assign(_size, 0);
  for (int y = 0; y < _k; ++y) {
    if (y % 2 == 0) {
      for (int x = 0; x < _k; ++x) _root_tour.push_back(y * _k + x);
    } else {
      for (int x = _k - 1; x >= 0; --x) _root_tour.push_back(y * _k + x);
    }
  }
  for (size_t i = 0; i < _root_tour.size(); ++i) {
    _tour_pos[_root_tour[i]] = (int)i;
  }
  // Spread initial root positions across message classes
  for (int m = 0; m < _num_msg_classes; ++m) {
    _root_idx[m] = (m * (_size / std::max(1, _num_msg_classes))) % _size;
  }
}

void PitstopMesh::AdvanceRootRouters(int sim_time) const {
  if (sim_time == _last_tour_cycle) return;
  int dt = (_last_tour_cycle < 0) ? 1 : (sim_time - _last_tour_cycle);
  _last_tour_cycle = sim_time;
  for (int m = 0; m < _num_msg_classes; ++m) {
    // Only advance Root when Done (no active golden packet for class m)
    if (_active_golden_pid[m] < 0) {
      _root_idx[m] = (_root_idx[m] + dt) % _size;
    } else if (sim_time - _golden_start_time[m] > 64) {
      // Safety lease expiration in case a golden packet exited silently
      _active_golden_pid[m] = -1;
    }
  }
}

bool PitstopMesh::IsRootRouter(int r, int mclass) const {
  return _root_tour[_root_idx[mclass]] == r;
}

bool PitstopMesh::TryPromoteGolden(int r, int mclass, int pid, int sim_time) const {
  if (_active_golden_pid[mclass] >= 0) return false;
  if (_root_tour[_root_idx[mclass]] != r) return false;
  _active_golden_pid[mclass] = pid;
  _golden_start_time[mclass] = sim_time;
  ++_golden_packet_count;
  return true;
}

void PitstopMesh::ReleaseGolden(int mclass, int pid) const {
  if (_active_golden_pid[mclass] == pid) {
    _active_golden_pid[mclass] = -1;
  }
}

bool PitstopMesh::IsActiveGolden(int mclass, int pid) const {
  return _active_golden_pid[mclass] == pid;
}

bool PitstopMesh::TryTriggerSpin(int pid, int sim_time, int wait_cycles) const {
  if (_spin_active_pid[0] == pid) return true;
  if (_spin_active_pid[0] >= 0 && sim_time < _spin_unlock_time) return false;
  // Global SPIN probe + sync lock (~16 cycles global sync cost!)
  _spin_active_pid[0] = pid;
  _spin_unlock_time = sim_time + 16;
  ++_spin_trigger_count;
  return true;
}

void PitstopMesh::ReleaseSpin(int pid) const {
  if (_spin_active_pid[0] == pid) {
    _spin_active_pid[0] = -1;
  }
}

void PitstopMesh::PrintTelemetry() const {
  if (_scheme == SCHEME_NONE) return;
  double g_pct = (_total_routed_packets > 0)
                     ? (100.0 * (double)_golden_packet_count / (double)_total_routed_packets)
                     : 0.0;
  std::cout << "PITSTOP_TELEMETRY scheme=" << _scheme
            << " total_pkts=" << _total_routed_packets
            << " golden_pkts=" << _golden_packet_count
            << " golden_pct=" << g_pct
            << " swap_misroutes=" << _swap_misroute_count
            << " spin_triggers=" << _spin_trigger_count
            << " drain_triggers=" << _drain_trigger_count << std::endl;
}

#include "recovery_manager.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <queue>

#include "booksim.hpp"
#include "network.hpp"
#include "routers/iq_router.hpp"
#include "buffer.hpp"
#include "buffer_state.hpp"
#include "globals.hpp"

RecoveryManager::RecoveryManager(Network *net, const Configuration &config)
  : _net(net),
    _scheme(NONE),
    _num_routers(net->NumRouters()),
    _vcs(config.GetInt("num_vcs")),
    _vc_buf_size(config.GetInt("vc_buf_size")),
    _timeout(config.GetInt("recovery_timeout")),
    _disha_max_misroutes(config.GetInt("disha_max_misroutes")),
    _swap_duty_cycle(config.GetInt("swap_duty_cycle")),
    _swap_max_pkt_size(config.GetInt("swap_max_pkt_size")),
    _drain_epoch(config.GetInt("drain_epoch")),
    _drain_predrain_window(config.GetInt("drain_predrain_window")),
    _sb_time_slice(config.GetInt("sb_time_slice")),
    _sb_vnets(config.GetInt("sb_vnets")),
    _dump_stats(config.GetInt("dump_recovery_stats") != 0),
    _disha_token_pid(-1),
    _disha_rr_cursor(0),
    _disha_token_seizures(0),
    _disha_recovered_pkts(0),
    _spin_epoch(4 * config.GetInt("recovery_timeout")),
    _spin_count(0),
    _spin_probes(0),
    _spin_probe_hops(0),
    _spin_move_hops(0),
    _spin_kill_moves(0),
    _spin_false_positives(0),
    _spin_sm_link_cycles(0),
    _spin_pkts_moved(0),
    _swap_initiated(0),
    _swap_succeeded(0),
    _swap_link_flits(0),
    _drain_windows(0),
    _drain_pkts_moved(0),
    _sb_tout_detections(0),
    _sb_ict_detections(0),
    _sb_updown_detections(0),
    _sb_recoveries(0),
    _sb_redirects(0),
    _ipdr_triggers(0),
    _ipdr_recovery_cycles(0)
{
  string s = config.GetStr("recovery_scheme");
  if (s == "disha") _scheme = DISHA;
  else if (s == "spin") _scheme = SPIN;
  else if (s == "swap") _scheme = SWAP;
  else if (s == "drain") _scheme = DRAIN;
  else if (s == "steered_bubble") _scheme = STEERED_BUBBLE;
  else if (s == "upp") _scheme = UPP;
  else if (s == "ipdr") _scheme = IPDR;
  else _scheme = NONE;

  if (_swap_duty_cycle < 1) _swap_duty_cycle = 1;
  if (_swap_max_pkt_size < 1) _swap_max_pkt_size = 1;
  if (_drain_epoch < 16) _drain_epoch = 16;
  if (_spin_epoch < 16) _spin_epoch = 16;

  _chiplet_meta.resize(_num_routers);
  for (int r = 0; r < _num_routers; ++r) {
    _chiplet_meta[r].router_chiplet_id = 0;
    _chiplet_meta[r].is_interposer = false;
    _chiplet_meta[r].is_boundary = false;
    _chiplet_meta[r].is_root = false;
    _chiplet_meta[r].root_chiplet_id = -1;
    _chiplet_meta[r].x = 0;
    _chiplet_meta[r].y = 0;
  }
}

void RecoveryManager::SetChipletMeta(int r, const ChipletMeta &meta)
{
  if (r >= 0 && r < _num_routers) {
    _chiplet_meta[r] = meta;
  }
}

void RecoveryManager::MarkPortType(int r, int out_port, bool v_up, bool v_down, bool is_d2d)
{
  if (r < 0 || r >= _num_routers) return;
  if (out_port >= 0 && out_port < (int)_out_links[r].size()) {
    _out_links[r][out_port].is_vertical_up = v_up;
    _out_links[r][out_port].is_vertical_down = v_down;
    _out_links[r][out_port].is_d2d = is_d2d;
    int peer = _out_links[r][out_port].peer_router;
    int pin = _out_links[r][out_port].peer_in_port;
    if (peer >= 0 && pin >= 0 && pin < (int)_in_links[peer].size()) {
      _in_links[peer][pin].is_vertical_up = v_up;
      _in_links[peer][pin].is_vertical_down = v_down;
      _in_links[peer][pin].is_d2d = is_d2d;
    }
  }
}

void RecoveryManager::MarkLinkFaulty(int r, int out_port)
{
  if (r < 0 || r >= _num_routers) return;
  if (out_port >= 0 && out_port < (int)_out_links[r].size()) {
    _out_links[r][out_port].is_faulty = true;
    int peer = _out_links[r][out_port].peer_router;
    int pin = _out_links[r][out_port].peer_in_port;
    if (peer >= 0 && pin >= 0 && pin < (int)_in_links[peer].size()) {
      _in_links[peer][pin].is_faulty = true;
    }
  }
}

IQRouter *RecoveryManager::_GetIQ(int r) const
{
  if (r < 0 || r >= _num_routers) return NULL;
  return dynamic_cast<IQRouter *>(_net->GetRouter(r));
}

void RecoveryManager::_BuildAdjacency()
{
  _out_links.assign(_num_routers, vector<PortLinkInfo>());
  _in_links.assign(_num_routers, vector<PortLinkInfo>());

  map<FlitChannel *, pair<int, int> > chan_to_src;
  for (int r = 0; r < _num_routers; ++r) {
    Router *rt = _net->GetRouter(r);
    int n_out = rt->NumOutputs();
    int n_in = rt->NumInputs();
    _out_links[r].resize(n_out);
    _in_links[r].resize(n_in);
    for (int p = 0; p < n_out; ++p) {
      PortLinkInfo info;
      info.peer_router = -1;
      info.peer_in_port = -1;
      info.peer_out_port = -1;
      info.is_local = true;
      info.is_faulty = false;
      info.is_vertical_up = false;
      info.is_vertical_down = false;
      info.is_d2d = false;
      _out_links[r][p] = info;
      FlitChannel *ch = rt->GetOutputChannel(p);
      if (ch) chan_to_src[ch] = make_pair(r, p);
    }
    for (int p = 0; p < n_in; ++p) {
      PortLinkInfo info;
      info.peer_router = -1;
      info.peer_in_port = -1;
      info.peer_out_port = -1;
      info.is_local = true;
      info.is_faulty = false;
      info.is_vertical_up = false;
      info.is_vertical_down = false;
      info.is_d2d = false;
      _in_links[r][p] = info;
    }
  }

  for (int r = 0; r < _num_routers; ++r) {
    Router *rt = _net->GetRouter(r);
    int n_in = rt->NumInputs();
    for (int p = 0; p < n_in; ++p) {
      FlitChannel *ch = rt->GetInputChannel(p);
      if (!ch) continue;
      map<FlitChannel *, pair<int, int> >::iterator it = chan_to_src.find(ch);
      if (it != chan_to_src.end()) {
        int src_r = it->second.first;
        int src_out = it->second.second;
        _in_links[r][p].peer_router = src_r;
        _in_links[r][p].peer_out_port = src_out;
        _in_links[r][p].is_local = false;

        _out_links[src_r][src_out].peer_router = r;
        _out_links[src_r][src_out].peer_in_port = p;
        _out_links[src_r][src_out].is_local = false;
      }
    }
  }
}

void RecoveryManager::_BuildDrainCycle()
{
  // Build a spanning-tree DFS tour covering every non-faulty bidirectional edge
  // (using U-turns at leaves), giving an elementary drain turn-table over all
  // unidirectional links of any connected regular or irregular topology.
  _drain_turn_table.assign(_num_routers, vector<int>());
  for (int r = 0; r < _num_routers; ++r) {
    _drain_turn_table[r].assign(_in_links[r].size(), -1);
  }

  // Build adjacency of non-faulty inter-router links
  vector<vector<pair<int, int> > > adj(_num_routers); // (out_port, peer_r)
  for (int r = 0; r < _num_routers; ++r) {
    for (int p = 0; p < (int)_out_links[r].size(); ++p) {
      if (!_out_links[r][p].is_local && !_out_links[r][p].is_faulty &&
          _out_links[r][p].peer_router >= 0) {
        adj[r].push_back(make_pair(p, _out_links[r][p].peer_router));
      }
    }
  }

  // For every router r, define a cyclic permutation over its active non-faulty
  // incident ports (Euler tour of a spanning tree / all edges via port rotation).
  // A classic planar/general rotation system: arriving on in_port (from peer u),
  // exit on the next active out_port in cyclic order (falling back to U-turn).
  // Even better: construct a spanning tree T; for every tree edge, Euler tour
  // visits every tree link in both directions in one single global cycle!
  vector<bool> visited(_num_routers, false);
  vector<vector<int> > tree_out_ports(_num_routers);
  queue<int> q;
  visited[0] = true;
  q.push(0);
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (size_t i = 0; i < adj[u].size(); ++i) {
      int out_p = adj[u][i].first;
      int v = adj[u][i].second;
      if (!visited[v]) {
        visited[v] = true;
        tree_out_ports[u].push_back(out_p);
        // find reverse out_port at v pointing to u
        for (size_t j = 0; j < adj[v].size(); ++j) {
          if (adj[v][j].second == u) {
            tree_out_ports[v].push_back(adj[v][j].first);
            break;
          }
        }
        q.push(v);
      }
    }
  }

  // For each router, map every in_port to the next tree_out_port in cyclic order
  // (for tree edges, this forms a single global Euler cycle visiting ALL routers;
  // for non-tree edges, route onto the first tree_out_port to merge into the cycle).
  for (int r = 0; r < _num_routers; ++r) {
    if (tree_out_ports[r].empty()) continue;
    for (int in_p = 0; in_p < (int)_in_links[r].size(); ++in_p) {
      if (_in_links[r][in_p].is_local || _in_links[r][in_p].is_faulty) continue;
      int peer = _in_links[r][in_p].peer_router;
      // Find which tree_out_port points back to peer
      int idx = -1;
      for (size_t k = 0; k < tree_out_ports[r].size(); ++k) {
        if (_out_links[r][tree_out_ports[r][k]].peer_router == peer) {
          idx = (int)k;
          break;
        }
      }
      if (idx >= 0) {
        int next_idx = (idx + 1) % (int)tree_out_ports[r].size();
        _drain_turn_table[r][in_p] = tree_out_ports[r][next_idx];
      } else {
        _drain_turn_table[r][in_p] = tree_out_ports[r][0];
      }
    }
  }
}

void RecoveryManager::Init()
{
  _BuildAdjacency();

  _spin_last_probe_time.assign(_num_routers, -_timeout);
  _swap_ptr_in.assign(_num_routers, 0);
  _swap_ptr_vc.assign(_num_routers, 0);

  _sb_up_timeslice.assign(_num_routers, 0);
  _sb_down_timeslice.assign(_num_routers, 0);
  _sb_last_tout_time.assign(_num_routers, -_timeout);
  _sb_last_ict_time.assign(_num_routers, -_timeout);
  _sb_tout_map.assign(_num_routers, 0);
  _sb_ict_map.assign(_num_routers, 0);
  _sb_updown_map.assign(_num_routers, 0);

  _ipdr_state.assign(_num_routers, IPDR_IDLE);
  _ipdr_trigger_time.assign(_num_routers, -1);
  _ipdr_finish_time.assign(_num_routers, -1);
  _ipdr_prio_pid.assign(16, -1);

  if (_scheme == DRAIN) {
    _BuildDrainCycle();
  }

  // Configure hidden recovery VC in IQRouter if DISHA or IPDR
  int hidden_vc = GetHiddenRecoveryVC();
  for (int r = 0; r < _num_routers; ++r) {
    IQRouter *iq = _GetIQ(r);
    if (iq) {
      iq->SetRecoveryManager(this);
      iq->SetHiddenRecoveryVC(hidden_vc);
    }
  }
}

int RecoveryManager::GetHiddenRecoveryVC() const
{
  if (_scheme == DISHA && _vcs >= 2) {
    return _vcs - 1;
  }
  if (_scheme == IPDR && _vcs >= 3) {
    return _vcs - 1;
  }
  return -1;
}

bool RecoveryManager::IsRouterInIPDRRecovery(int r) const
{
  if (_scheme != IPDR || r < 0 || r >= _num_routers) return false;
  return _ipdr_state[r] == IPDR_RECOVERY;
}

bool RecoveryManager::CheckIPDRVCAllowed(int r, int in_vc, int out_vc, const Flit *f) const
{
  if (_scheme != IPDR || !f) return true;
  int hidden = GetHiddenRecoveryVC();
  if (f->in_recovery_lane) {
    // Prioritized packet may use any VC (including normal VCs)
    return true;
  }
  if (out_vc == hidden) {
    return false;
  }
  if (_ipdr_state[r] != IPDR_RECOVERY) {
    return true;
  }
  // Enforce IPDR Section III-D VN separation rules during s_recovery:
  int normal_vcs = (hidden >= 0) ? hidden : _vcs;
  int half = normal_vcs / 2;
  if (half < 1) return true;
  bool in_vn1 = (in_vc >= half && in_vc < normal_vcs);
  bool out_vn0 = (out_vc >= 0 && out_vc < half);
  bool out_vn1 = (out_vc >= half && out_vc < normal_vcs);

  // Rule 1: VN1 -> VN0 prohibited
  if (in_vn1 && out_vn0) return false;

  // Determine chiplet membership of src, dst, cur
  int cur_c = _chiplet_meta[r].router_chiplet_id;
  int src_c = (f->src >= 0 && f->src < _num_routers) ? _chiplet_meta[f->src].router_chiplet_id : cur_c;
  int dst_c = (f->dest >= 0 && f->dest < _num_routers) ? _chiplet_meta[f->dest].router_chiplet_id : cur_c;

  // Rule 2: Outbound packets (dest in another chiplet) -> VN1 only
  if (dst_c != cur_c) {
    return out_vn1;
  }
  // Rule 3: Inbound packets (from another chiplet, destined to cur chiplet) -> VN0 only
  // (if already in VN1, treated as intra-chiplet per paper)
  if (src_c != cur_c && dst_c == cur_c && !in_vn1) {
    return out_vn0;
  }
  return true;
}

bool RecoveryManager::IsDRAINPreDrain(int sim_time) const
{
  if (_scheme != DRAIN || sim_time <= 0) return false;
  int phase = sim_time % _drain_epoch;
  return (phase >= _drain_epoch - _drain_predrain_window);
}

void RecoveryManager::OnFlitEjected(const Flit *f, int router_id)
{
  if (!f) return;
  if (_scheme == DISHA && f->head && f->pid == _disha_token_pid) {
    _disha_token_pid = -1;
    ++_disha_recovered_pkts;
  }
  if (_scheme == IPDR && f->head && f->in_recovery_lane) {
    int c = (router_id >= 0 && router_id < _num_routers) ? _chiplet_meta[router_id].router_chiplet_id : 0;
    if (c >= 0 && c < (int)_ipdr_prio_pid.size() && _ipdr_prio_pid[c] == f->pid) {
      _ipdr_prio_pid[c] = -1;
      int now = GetSimTime();
      // Broadcast finish message (2'b10) across chiplet via 2-bit wire grid
      int rx = _chiplet_meta[router_id].x;
      int ry = _chiplet_meta[router_id].y;
      for (int r = 0; r < _num_routers; ++r) {
        if (_chiplet_meta[r].router_chiplet_id == c) {
          int dist = abs(_chiplet_meta[r].x - rx) + abs(_chiplet_meta[r].y - ry);
          _ipdr_finish_time[r] = now + dist + 1;
        }
      }
    }
  }
}

bool RecoveryManager::_CanTransferPacket(int r, int in_port, int vc) const
{
  if (r < 0 || r >= _num_routers) return false;
  if (in_port < 0 || in_port >= (int)_in_links[r].size()) return false;
  if (_in_links[r][in_port].is_local || _in_links[r][in_port].is_faulty) return false;
  IQRouter *iq = _GetIQ(r);
  if (!iq) return false;
  return iq->CanExtractWholePacket(in_port, vc);
}

void RecoveryManager::_AdjustUpstreamBufferState(int r, int in_port, int vc,
                                                 int delta, int new_pid, bool mark_occupied)
{
  int up_r = _in_links[r][in_port].peer_router;
  int up_out = _in_links[r][in_port].peer_out_port;
  if (up_r < 0 || up_out < 0) return;
  IQRouter *up_iq = _GetIQ(up_r);
  if (!up_iq) return;
  BufferState *bs = up_iq->GetNextBufferState(up_out);
  if (bs) {
    bs->AdjustOccupancyForRecovery(vc, delta, new_pid, mark_occupied);
  }
}

bool RecoveryManager::_AtomicSwapPair(int r1, int in1, int vc1,
                                      int r2, int in2, int vc2,
                                      int freeze_cycles)
{
  if (!_CanTransferPacket(r1, in1, vc1) || !_CanTransferPacket(r2, in2, vc2)) {
    return false;
  }
  IQRouter *iq1 = _GetIQ(r1);
  IQRouter *iq2 = _GetIQ(r2);
  int sz1 = iq1->FrontPacketSize(in1, vc1);
  int sz2 = iq2->FrontPacketSize(in2, vc2);
  if (sz1 <= 0 || sz2 <= 0) return false;

  // Verify upstream BufferState capacity bounds for length difference
  int up1_r = _in_links[r1][in1].peer_router;
  int up1_out = _in_links[r1][in1].peer_out_port;
  int up2_r = _in_links[r2][in2].peer_router;
  int up2_out = _in_links[r2][in2].peer_out_port;
  BufferState *bs1 = _GetIQ(up1_r)->GetNextBufferState(up1_out);
  BufferState *bs2 = _GetIQ(up2_r)->GetNextBufferState(up2_out);
  if (!bs1 || !bs2) return false;
  if (bs1->OccupancyFor(vc1) + (sz2 - sz1) > bs1->LimitFor(vc1)) return false;
  if (bs2->OccupancyFor(vc2) + (sz1 - sz2) > bs2->LimitFor(vc2)) return false;
  if (bs1->OccupancyFor(vc1) + (sz2 - sz1) < 0) return false;
  if (bs2->OccupancyFor(vc2) + (sz1 - sz2) < 0) return false;

  vector<Flit *> p1 = iq1->ExtractWholePacket(in1, vc1);
  vector<Flit *> p2 = iq2->ExtractWholePacket(in2, vc2);
  if (p1.empty() || p2.empty()) return false;

  // Place p2 into (r1, in1, vc1) and p1 into (r2, in2, vc2)
  iq1->InjectWholePacket(in1, vc1, p2);
  iq2->InjectWholePacket(in2, vc2, p1);

  _AdjustUpstreamBufferState(r1, in1, vc1, sz2 - sz1, p2.front()->pid, true);
  _AdjustUpstreamBufferState(r2, in2, vc2, sz1 - sz2, p1.front()->pid, true);

  int until = GetSimTime() + freeze_cycles;
  // Freeze the bidirectional link between r1 and r2
  iq1->FreezePort(up2_out, until);
  iq2->FreezePort(up1_out, until);
  return true;
}

bool RecoveryManager::_AtomicRingShift(const vector<int> &routers,
                                       const vector<int> &in_ports,
                                       const vector<int> &vcs,
                                       int freeze_cycles)
{
  size_t m = routers.size();
  if (m < 2) return false;

  // Check all distinct slots
  set<pair<int, pair<int, int> > > uniq;
  vector<int> sizes(m, 0);
  for (size_t i = 0; i < m; ++i) {
    pair<int, pair<int, int> > key = make_pair(routers[i], make_pair(in_ports[i], vcs[i]));
    if (uniq.count(key)) return false;
    uniq.insert(key);
    if (!_CanTransferPacket(routers[i], in_ports[i], vcs[i])) return false;
    sizes[i] = _GetIQ(routers[i])->FrontPacketSize(in_ports[i], vcs[i]);
    if (sizes[i] <= 0) return false;
  }

  // Check upstream BufferState bounds for every shifted slot:
  // slot i will receive packet from slot (i + m - 1) % m
  for (size_t i = 0; i < m; ++i) {
    size_t prev = (i + m - 1) % m;
    int delta = sizes[prev] - sizes[i];
    int up_r = _in_links[routers[i]][in_ports[i]].peer_router;
    int up_out = _in_links[routers[i]][in_ports[i]].peer_out_port;
    BufferState *bs = _GetIQ(up_r)->GetNextBufferState(up_out);
    if (!bs) return false;
    int new_occ = bs->OccupancyFor(vcs[i]) + delta;
    if (new_occ < 0 || new_occ > bs->LimitFor(vcs[i])) return false;
  }

  vector<vector<Flit *> > pkts(m);
  for (size_t i = 0; i < m; ++i) {
    pkts[i] = _GetIQ(routers[i])->ExtractWholePacket(in_ports[i], vcs[i]);
  }

  int until = GetSimTime() + freeze_cycles;
  for (size_t i = 0; i < m; ++i) {
    size_t prev = (i + m - 1) % m;
    int delta = sizes[prev] - sizes[i];
    _GetIQ(routers[i])->InjectWholePacket(in_ports[i], vcs[i], pkts[prev]);
    _AdjustUpstreamBufferState(routers[i], in_ports[i], vcs[i], delta, pkts[prev].front()->pid, true);
    int up_r = _in_links[routers[i]][in_ports[i]].peer_router;
    int up_out = _in_links[routers[i]][in_ports[i]].peer_out_port;
    if (up_r >= 0 && up_out >= 0) {
      _GetIQ(up_r)->FreezePort(up_out, until);
    }
  }
  return true;
}

void RecoveryManager::Evaluate()
{
  if (_scheme == NONE) return;
  int now = GetSimTime();
  switch (_scheme) {
    case DISHA: _StepDISHA(now); break;
    case SPIN: _StepSPIN(now); break;
    case SWAP: _StepSWAP(now); break;
    case DRAIN: _StepDRAIN(now); break;
    case STEERED_BUBBLE: _StepSteeredBubble(now); break;
    case UPP: _StepUPP(now); break;
    case IPDR: _StepIPDR(now); break;
    default: break;
  }
}

// ============================================================================
// 1. DISHA (ISCA 1995): Central Deadlock Buffer + Global Token + T_out
// ============================================================================
void RecoveryManager::_StepDISHA(int sim_time)
{
  int db_vc = GetHiddenRecoveryVC();
  if (db_vc < 0) return;

  // If token is currently held, check if holder still exists (safety)
  if (_disha_token_pid >= 0) return;

  // Scan routers in round-robin order for a packet stalled > _timeout
  for (int offset = 0; offset < _num_routers; ++offset) {
    int r = (_disha_rr_cursor + offset) % _num_routers;
    IQRouter *iq = _GetIQ(r);
    if (!iq) continue;
    int n_in = iq->NumInputs();
    for (int in = 0; in < n_in; ++in) {
      for (int vc = 0; vc < db_vc; ++vc) {
        if (iq->GetVCWaitCycles(in, vc) >= _timeout) {
          Flit *f = iq->PeekFrontFlit(in, vc);
          if (f && f->head && !f->in_recovery_lane && f->dest != r) {
            // Seize the Token and promote packet to Deadlock Buffer lane
            _disha_token_pid = f->pid;
            _disha_rr_cursor = (r + 1) % _num_routers;
            ++_disha_token_seizures;
            f->in_recovery_lane = true;
            iq->ForceRerouteVC(in, vc);
            return;
          }
        }
      }
    }
  }
}

// ============================================================================
// 2. SPIN (ISCA 2018): Probe + Rotating Priority + Synchronized 1-Hop Spin
// ============================================================================
void RecoveryManager::_StepSPIN(int sim_time)
{
  int epoch_idx = sim_time / _spin_epoch;
  int high_prio_base = epoch_idx % _num_routers;

  auto get_prio = [&](int r) {
    return (r - high_prio_base + _num_routers) % _num_routers;
  };

  for (int r = 0; r < _num_routers; ++r) {
    if (sim_time - _spin_last_probe_time[r] < _timeout) continue;
    IQRouter *iq = _GetIQ(r);
    if (!iq) continue;
    int n_in = iq->NumInputs();
    int start_in = -1, start_vc = -1, start_out = -1;

    for (int in = 0; in < n_in; ++in) {
      if (_in_links[r][in].is_local) continue;
      if (!iq->AllVCsOccupied(in)) continue;
      for (int vc = 0; vc < _vcs; ++vc) {
        if (iq->GetVCWaitCycles(in, vc) >= _timeout && _CanTransferPacket(r, in, vc)) {
          int out_p = iq->GetRequestedOutPort(in, vc);
          if (out_p >= 0 && !_out_links[r][out_p].is_local && !_out_links[r][out_p].is_faulty) {
            start_in = in;
            start_vc = vc;
            start_out = out_p;
            break;
          }
        }
      }
      if (start_in >= 0) break;
    }

    if (start_in < 0) continue;

    _spin_last_probe_time[r] = sim_time;
    ++_spin_probes;
    int init_prio = get_prio(r);

    // Bounded DFS probe through dependency graph (all VCs occupied at each traversed port)
    struct Node {
      int r, in_p, vc, out_p;
    };
    vector<Node> path;
    path.push_back({r, start_in, start_vc, start_out});
    set<int> visited_routers;
    visited_routers.insert(r);

    bool found_cycle = false;
    int max_hops = min(_num_routers, 32);

    // Greedy/DFS trace following blocked dependencies
    int cur_r = r, cur_out = start_out;
    for (int step = 0; step < max_hops; ++step) {
      ++_spin_probe_hops;
      ++_spin_sm_link_cycles;
      int nxt_r = _out_links[cur_r][cur_out].peer_router;
      int nxt_in = _out_links[cur_r][cur_out].peer_in_port;
      if (nxt_r < 0 || nxt_in < 0) break;

      if (nxt_r == r && nxt_in == start_in) {
        found_cycle = true;
        break;
      }
      if (visited_routers.count(nxt_r)) break;
      // Rotating priority check: drop probe if intermediate router has strictly higher priority
      // (lower rank value = higher priority)
      if (get_prio(nxt_r) < init_prio) break;

      IQRouter *niq = _GetIQ(nxt_r);
      if (!niq || !niq->AllVCsOccupied(nxt_in)) break;

      // Pick a blocked complete-packet VC at nxt_in requesting a non-local out_port
      int pick_vc = -1, pick_out = -1;
      for (int vc = 0; vc < _vcs; ++vc) {
        if (_CanTransferPacket(nxt_r, nxt_in, vc)) {
          int op = niq->GetRequestedOutPort(nxt_r < 0 ? 0 : nxt_in, vc);
          if (op >= 0 && !_out_links[nxt_r][op].is_local && !_out_links[nxt_r][op].is_faulty) {
            pick_vc = vc;
            pick_out = op;
            // Prefer edge that closes the loop back to r
            if (_out_links[nxt_r][op].peer_router == r &&
                _out_links[nxt_r][op].peer_in_port == start_in) {
              break;
            }
          }
        }
      }
      if (pick_vc < 0) break;

      visited_routers.insert(nxt_r);
      path.push_back({nxt_r, nxt_in, pick_vc, pick_out});
      cur_r = nxt_r;
      cur_out = pick_out;
    }

    if (found_cycle && path.size() >= 2) {
      // Phase II: Move SM traversal along loop
      _spin_move_hops += (long long)path.size();
      _spin_sm_link_cycles += (long long)path.size();

      // Check if any packet in the loop actually had a free alternative output VC (false positive)
      bool is_false_pos = false;
      vector<int> rs, ins, vcs;
      int max_pkt_sz = 1;
      for (size_t i = 0; i < path.size(); ++i) {
        rs.push_back(path[i].r);
        ins.push_back(path[i].in_p);
        vcs.push_back(path[i].vc);
        IQRouter *piq = _GetIQ(path[i].r);
        int psz = piq->FrontPacketSize(path[i].in_p, path[i].vc);
        if (psz > max_pkt_sz) max_pkt_sz = psz;
        if (piq->HasAlternativeFreeOutput(path[i].in_p, path[i].vc)) {
          is_false_pos = true;
        }
      }

      // Phase III: Synchronized 1-hop spin
      int freeze = max_pkt_sz + 1;
      if (_AtomicRingShift(rs, ins, vcs, freeze)) {
        ++_spin_count;
        _spin_pkts_moved += (long long)path.size();
        if (is_false_pos) ++_spin_false_positives;
      } else {
        ++_spin_kill_moves;
        _spin_sm_link_cycles += (long long)path.size();
      }
    }
  }
}

// ============================================================================
// 3. SWAP (MICRO 2019): Periodic TDM In-Place Adjacent Packet Swap
// ============================================================================
void RecoveryManager::_StepSWAP(int sim_time)
{
  int m = _swap_max_pkt_size;
  if (sim_time % m != 0) return;

  long long slot = (sim_time / m) % ((long long)_swap_duty_cycle * _num_routers);
  if (slot >= _num_routers) return;

  int r = (int)slot;
  IQRouter *iq = _GetIQ(r);
  if (!iq) return;

  int n_in = iq->NumInputs();
  int total_slots = n_in * _vcs;
  int start_idx = _swap_ptr_in[r] * _vcs + _swap_ptr_vc[r];

  int fwd_in = -1, fwd_vc = -1, fwd_out = -1;
  for (int off = 0; off < total_slots; ++off) {
    int idx = (start_idx + off) % total_slots;
    int in_p = idx / _vcs;
    int vc = idx % _vcs;
    if (_in_links[r][in_p].is_local) continue;
    if (!_CanTransferPacket(r, in_p, vc)) continue;
    int out_p = iq->GetRequestedOutPort(in_p, vc);
    if (out_p >= 0 && !_out_links[r][out_p].is_local && !_out_links[r][out_p].is_faulty) {
      fwd_in = in_p;
      fwd_vc = vc;
      fwd_out = out_p;
      _swap_ptr_in[r] = ((idx + 1) % total_slots) / _vcs;
      _swap_ptr_vc[r] = ((idx + 1) % total_slots) % _vcs;
      break;
    }
  }

  if (fwd_in < 0) return;

  int down_r = _out_links[r][fwd_out].peer_router;
  int down_in = _out_links[r][fwd_out].peer_in_port;
  if (down_r < 0 || down_in < 0) return;

  IQRouter *diq = _GetIQ(down_r);
  if (!diq) return;

  // Condition 1: downstream port must have ALL VCs occupied (otherwise normal credits suffice)
  if (!diq->AllVCsOccupied(down_in)) return;

  ++_swap_initiated;

  // Select swapBack at downstream input port (same VC if complete, else any complete VC)
  int back_vc = -1;
  if (_CanTransferPacket(down_r, down_in, fwd_vc)) {
    back_vc = fwd_vc;
  } else {
    for (int vc = 0; vc < _vcs; ++vc) {
      if (_CanTransferPacket(down_r, down_in, vc)) {
        back_vc = vc;
        break;
      }
    }
  }
  if (back_vc < 0) return;

  int sz1 = iq->FrontPacketSize(fwd_in, fwd_vc);
  int sz2 = diq->FrontPacketSize(down_in, back_vc);
  int freeze = 4 + max(sz1, sz2); // 4-cycle handshake + m-cycle serialization

  if (_AtomicSwapPair(r, fwd_in, fwd_vc, down_r, down_in, back_vc, freeze)) {
    ++_swap_succeeded;
    _swap_link_flits += (sz1 + sz2);
    // Prioritize newly arrived swapFwd at downstream router
    _swap_ptr_in[down_r] = down_in;
    _swap_ptr_vc[down_r] = back_vc;
  }
}

// ============================================================================
// 4. DRAIN (HPCA 2020): Periodic Synchronized Escape-VC Cycle Drain
// ============================================================================
void RecoveryManager::_StepDRAIN(int sim_time)
{
  if (sim_time <= 0) return;
  if (sim_time % _drain_epoch != 0) return;

  ++_drain_windows;
  int escape_vc = 0;

  // Trace all closed cycles of occupied Escape-VC (vc=0) slots along _drain_turn_table
  // AND also shift open chains where the downstream Escape VC is empty!
  // First: handle closed rings along drain_turn_table via _AtomicRingShift.
  set<pair<int, int> > handled;
  for (int r = 0; r < _num_routers; ++r) {
    for (int in_p = 0; in_p < (int)_in_links[r].size(); ++in_p) {
      if (_in_links[r][in_p].is_local || _in_links[r][in_p].is_faulty) continue;
      if (handled.count(make_pair(r, in_p))) continue;
      if (!_CanTransferPacket(r, in_p, escape_vc)) continue;

      // Follow drain_turn_table
      vector<int> rs, ins, vcs;
      set<pair<int, int> > local_vis;
      int cr = r, cin = in_p;
      bool closed = false;
      while (true) {
        if (local_vis.count(make_pair(cr, cin))) {
          if (cr == r && cin == in_p) closed = true;
          break;
        }
        if (!_CanTransferPacket(cr, cin, escape_vc)) break;
        local_vis.insert(make_pair(cr, cin));
        rs.push_back(cr);
        ins.push_back(cin);
        vcs.push_back(escape_vc);
        int out_p = _drain_turn_table[cr][cin];
        if (out_p < 0 || _out_links[cr][out_p].is_faulty) break;
        int nr = _out_links[cr][out_p].peer_router;
        int nin = _out_links[cr][out_p].peer_in_port;
        if (nr < 0 || nin < 0) break;
        cr = nr;
        cin = nin;
      }

      if (closed && rs.size() >= 2) {
        if (_AtomicRingShift(rs, ins, vcs, _swap_max_pkt_size)) {
          _drain_pkts_moved += (long long)rs.size();
          for (size_t i = 0; i < rs.size(); ++i) {
            handled.insert(make_pair(rs[i], ins[i]));
          }
        }
      } else {
        // Not a closed occupied ring: force-reroute head along drain_turn_table
        // so it makes guaranteed forward progress into the free downstream slot
        int out_p = _drain_turn_table[r][in_p];
        if (out_p >= 0 && !_out_links[r][out_p].is_faulty) {
          IQRouter *iq = _GetIQ(r);
          if (iq && iq->GetVCWaitCycles(in_p, escape_vc) >= 4) {
            iq->ForceDrainPort(in_p, escape_vc, out_p);
            ++_drain_pkts_moved;
          }
        }
      }
    }
  }
}

// ============================================================================
// 5. Steered Bubble (ACM TACO 2025): Up-Down Detection + Interposer Bubble
// ============================================================================
void RecoveryManager::_StepSteeredBubble(int sim_time)
{
  // Decrement active time slices
  for (int r = 0; r < _num_routers; ++r) {
    if (_sb_up_timeslice[r] > 0) --_sb_up_timeslice[r];
    if (_sb_down_timeslice[r] > 0) --_sb_down_timeslice[r];
  }

  // Group interposer routers by their associated chiplet
  map<int, vector<int> > chiplet_up_blocked;
  map<int, vector<int> > chiplet_down_blocked;

  for (int r = 0; r < _num_routers; ++r) {
    if (!_chiplet_meta[r].is_interposer) continue;
    IQRouter *iq = _GetIQ(r);
    if (!iq) continue;
    int cid = _chiplet_meta[r].root_chiplet_id;

    // Check Down vertical input port (from chiplet to interposer) -> Tout
    bool down_blocked = false;
    for (int in_p = 0; in_p < (int)_in_links[r].size(); ++in_p) {
      if (!_in_links[r][in_p].is_vertical_down) continue;
      for (int vc = 0; vc < _vcs; ++vc) {
        if (iq->GetVCWaitCycles(in_p, vc) >= _timeout) {
          down_blocked = true;
          break;
        }
      }
      if (down_blocked) break;
    }
    if (down_blocked) {
      if (sim_time - _sb_last_tout_time[r] >= _timeout) {
        _sb_last_tout_time[r] = sim_time;
        ++_sb_tout_detections;
        ++_sb_tout_map[r];
      }
      if (_sb_down_timeslice[r] <= 0) {
        chiplet_down_blocked[cid].push_back(r);
      }
    }

    // Check Up vertical output port (from interposer to chiplet) -> ICT
    bool up_inactive = false;
    for (int out_p = 0; out_p < (int)_out_links[r].size(); ++out_p) {
      if (!_out_links[r][out_p].is_vertical_up || _out_links[r][out_p].is_faulty) continue;
      if (iq->GetOutPortInactiveCycles(out_p) >= _timeout && iq->HasPacketWaitingForOutPort(out_p)) {
        up_inactive = true;
        break;
      }
    }
    if (up_inactive) {
      if (sim_time - _sb_last_ict_time[r] >= _timeout) {
        _sb_last_ict_time[r] = sim_time;
        ++_sb_ict_detections;
        ++_sb_ict_map[r];
      }
      if (_sb_up_timeslice[r] <= 0) {
        chiplet_up_blocked[cid].push_back(r);
      }
    }
  }

  // Algorithm 1 (Root Router Round-Robin Time-Slice Scheduling):
  // Pair blocked UP_j and DOWN_k on the same chiplet
  for (map<int, vector<int> >::iterator it = chiplet_down_blocked.begin();
       it != chiplet_down_blocked.end(); ++it) {
    int cid = it->first;
    vector<int> &downs = it->second;
    vector<int> &ups = chiplet_up_blocked[cid];
    if (downs.empty() || ups.empty()) continue;

    int down_r = downs[0];
    int up_r = ups[0];
    _sb_down_timeslice[down_r] = _sb_time_slice;
    _sb_up_timeslice[up_r] = _sb_time_slice;
    ++_sb_updown_detections;
    ++_sb_updown_map[down_r];

    // Execute Steered Bubble along preset loop:
    // find a blocked cycle or swap along (down_r <-> down_bound) and (up_r <-> up_bound)
    // to break the inter-chiplet hold-and-wait immediately.
    int down_in = -1;
    for (int p = 0; p < (int)_in_links[down_r].size(); ++p) {
      if (_in_links[down_r][p].is_vertical_down) { down_in = p; break; }
    }
    int up_out = -1;
    for (int p = 0; p < (int)_out_links[up_r].size(); ++p) {
      if (_out_links[up_r][p].is_vertical_up && !_out_links[up_r][p].is_faulty) { up_out = p; break; }
    }
    if (down_in < 0 || up_out < 0) continue;

    int down_bound = _in_links[down_r][down_in].peer_router;
    int up_bound = _out_links[up_r][up_out].peer_router;
    int up_bound_in = _out_links[up_r][up_out].peer_in_port;
    if (down_bound < 0 || up_bound < 0) continue;

    // Pick VC with fewest redirection records at down_r (down_in) and up_bound (up_bound_in)
    IQRouter *diq = _GetIQ(down_r);
    IQRouter *ubiq = _GetIQ(up_bound);
    int vc_d = -1, best_red_d = 1e9;
    for (int vc = 0; vc < _vcs; ++vc) {
      if (_CanTransferPacket(down_r, down_in, vc)) {
        Flit *f = diq->PeekFrontFlit(down_in, vc);
        if (f && f->redirects < best_red_d) {
          best_red_d = f->redirects;
          vc_d = vc;
        }
      }
    }
    int vc_u = -1, best_red_u = 1e9;
    for (int vc = 0; vc < _vcs; ++vc) {
      if (_CanTransferPacket(up_bound, up_bound_in, vc)) {
        Flit *f = ubiq->PeekFrontFlit(up_bound_in, vc);
        if (f && f->redirects < best_red_u) {
          best_red_u = f->redirects;
          vc_u = vc;
        }
      }
    }

    if (vc_d >= 0 && vc_u >= 0) {
      // Packet Redirection along the preset interposer-chiplet loop
      Flit *fd = diq->PeekFrontFlit(down_in, vc_d);
      Flit *fu = ubiq->PeekFrontFlit(up_bound_in, vc_u);
      if (fd) ++fd->redirects;
      if (fu) ++fu->redirects;
      if (_AtomicSwapPair(down_r, down_in, vc_d, up_bound, up_bound_in, vc_u, _swap_max_pkt_size + 2)) {
        ++_sb_recoveries;
        _sb_redirects += 2;
      }
    }
  }
}

// ============================================================================
// 5b. UPP (Upward Packet Popup baseline from Steered Bubble)
// ============================================================================
void RecoveryManager::_StepUPP(int sim_time)
{
  // Triggers on Tout alone (higher false positive rate than Up-Down)
  for (int r = 0; r < _num_routers; ++r) {
    if (!_chiplet_meta[r].is_interposer) continue;
    if (sim_time - _sb_last_tout_time[r] < _timeout) continue;
    IQRouter *iq = _GetIQ(r);
    if (!iq) continue;
    for (int in_p = 0; in_p < (int)_in_links[r].size(); ++in_p) {
      if (!_in_links[r][in_p].is_vertical_down) continue;
      for (int vc = 0; vc < _vcs; ++vc) {
        if (iq->GetVCWaitCycles(in_p, vc) >= _timeout && _CanTransferPacket(r, in_p, vc)) {
          _sb_last_tout_time[r] = sim_time;
          ++_sb_tout_detections;
          // Swap with a blocked neighbor on interposer to break wait cycle (with UPP penalty)
          int out_p = iq->GetRequestedOutPort(in_p, vc);
          if (out_p >= 0 && !_out_links[r][out_p].is_local && !_out_links[r][out_p].is_faulty) {
            int peer = _out_links[r][out_p].peer_router;
            int pin = _out_links[r][out_p].peer_in_port;
            for (int pvc = 0; pvc < _vcs; ++pvc) {
              if (_CanTransferPacket(peer, pin, pvc)) {
                if (_AtomicSwapPair(r, in_p, vc, peer, pin, pvc, _swap_max_pkt_size + 4)) {
                  ++_sb_recoveries;
                  break;
                }
              }
            }
          }
          break;
        }
      }
    }
  }
}

// ============================================================================
// 6. IPDR (IEEE TVLSI 2025): Boundary IPDR Buffer + 2-bit Wire Grid + VN Sep
// ============================================================================
void RecoveryManager::_StepIPDR(int sim_time)
{
  int ipdr_vc = GetHiddenRecoveryVC();
  if (ipdr_vc < 0) return;

  // 1. Process scheduled 2-bit wire grid messages (2'b01 trigger, 2'b10 finish)
  for (int r = 0; r < _num_routers; ++r) {
    if (_ipdr_trigger_time[r] >= 0 && sim_time >= _ipdr_trigger_time[r]) {
      _ipdr_state[r] = IPDR_RECOVERY;
      _ipdr_trigger_time[r] = -1;
    }
    if (_ipdr_finish_time[r] >= 0 && sim_time >= _ipdr_finish_time[r]) {
      _ipdr_state[r] = IPDR_DD;
      _ipdr_finish_time[r] = -1;
    }
    if (_ipdr_state[r] == IPDR_RECOVERY) {
      ++_ipdr_recovery_cycles;
    }
  }

  // 2. Monitor dd_counter on boundary routers for blocked inbound packets
  for (int r = 0; r < _num_routers; ++r) {
    if (!_chiplet_meta[r].is_boundary) continue;
    int cid = _chiplet_meta[r].router_chiplet_id;
    if (cid < 0 || cid >= (int)_ipdr_prio_pid.size()) continue;
    if (_ipdr_prio_pid[cid] >= 0) continue; // recovery already active on this chiplet

    IQRouter *iq = _GetIQ(r);
    if (!iq) continue;

    // Look for an inbound D2D packet blocked >= _timeout (128 cycles)
    for (int in_p = 0; in_p < (int)_in_links[r].size(); ++in_p) {
      if (!_in_links[r][in_p].is_d2d) continue;
      for (int vc = 0; vc < ipdr_vc; ++vc) {
        if (iq->GetVCWaitCycles(in_p, vc) >= _timeout) {
          Flit *f = iq->PeekFrontFlit(in_p, vc);
          if (f && f->head && !f->in_recovery_lane) {
            // Trigger IPDR recovery!
            f->in_recovery_lane = true;
            _ipdr_prio_pid[cid] = f->pid;
            ++_ipdr_triggers;
            _ipdr_state[r] = IPDR_RECOVERY;
            iq->ForceRerouteVC(in_p, vc);

            // Broadcast 2'b01 across chiplet via 2-bit wire grid (1 cycle/hop)
            int bx = _chiplet_meta[r].x;
            int by = _chiplet_meta[r].y;
            for (int o = 0; o < _num_routers; ++o) {
              if (_chiplet_meta[o].router_chiplet_id == cid && o != r) {
                int dist = abs(_chiplet_meta[o].x - bx) + abs(_chiplet_meta[o].y - by);
                _ipdr_trigger_time[o] = sim_time + dist;
              }
            }
            break;
          }
        }
      }
      if (_ipdr_prio_pid[cid] >= 0) break;
    }
  }
}

void RecoveryManager::PrintStats(ostream &os) const
{
  if (!_dump_stats || _scheme == NONE) return;
  os << "=== Deadlock Recovery Statistics ===" << endl;
  if (_scheme == DISHA) {
    os << "DISHA_TOKEN_SEIZURES = " << _disha_token_seizures << endl;
    os << "DISHA_RECOVERED_PACKETS = " << _disha_recovered_pkts << endl;
  } else if (_scheme == SPIN) {
    os << "SPIN_COUNT = " << _spin_count << endl;
    os << "SPIN_PROBES = " << _spin_probes << endl;
    os << "SPIN_PROBE_HOPS = " << _spin_probe_hops << endl;
    os << "SPIN_MOVE_HOPS = " << _spin_move_hops << endl;
    os << "SPIN_KILL_MOVES = " << _spin_kill_moves << endl;
    os << "SPIN_FALSE_POSITIVES = " << _spin_false_positives << endl;
    os << "SPIN_SM_LINK_CYCLES = " << _spin_sm_link_cycles << endl;
    os << "SPIN_PACKETS_MOVED = " << _spin_pkts_moved << endl;
  } else if (_scheme == SWAP) {
    os << "SWAP_INITIATED = " << _swap_initiated << endl;
    os << "SWAP_SUCCEEDED = " << _swap_succeeded << endl;
    os << "SWAP_LINK_FLITS = " << _swap_link_flits << endl;
  } else if (_scheme == DRAIN) {
    os << "DRAIN_WINDOWS = " << _drain_windows << endl;
    os << "DRAIN_PACKETS_MOVED = " << _drain_pkts_moved << endl;
  } else if (_scheme == STEERED_BUBBLE || _scheme == UPP) {
    os << "SB_TOUT_DETECTIONS = " << _sb_tout_detections << endl;
    os << "SB_ICT_DETECTIONS = " << _sb_ict_detections << endl;
    os << "SB_UPDOWN_DETECTIONS = " << _sb_updown_detections << endl;
    os << "SB_RECOVERIES = " << _sb_recoveries << endl;
    os << "SB_REDIRECTS = " << _sb_redirects << endl;
    os << "SB_TOUT_MAP =";
    for (int r = 0; r < _num_routers; ++r) {
      if (_chiplet_meta[r].is_interposer) os << " " << _sb_tout_map[r];
    }
    os << endl;
    os << "SB_ICT_MAP =";
    for (int r = 0; r < _num_routers; ++r) {
      if (_chiplet_meta[r].is_interposer) os << " " << _sb_ict_map[r];
    }
    os << endl;
    os << "SB_UPDOWN_MAP =";
    for (int r = 0; r < _num_routers; ++r) {
      if (_chiplet_meta[r].is_interposer) os << " " << _sb_updown_map[r];
    }
    os << endl;
  } else if (_scheme == IPDR) {
    os << "IPDR_TRIGGERS = " << _ipdr_triggers << endl;
    os << "IPDR_RECOVERY_CYCLES = " << _ipdr_recovery_cycles << endl;
  }
}

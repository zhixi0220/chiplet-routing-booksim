#include "chiplet_recovery.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <sstream>

#include "booksim.hpp"
#include "random_utils.hpp"
#include "misc_utils.hpp"
#include "globals.hpp"
#include "recovery_manager.hpp"
#include "routers/iq_router.hpp"

ChipletRecoveryNet *gChipletRecoveryNet = NULL;

ChipletRecoveryNet::ChipletRecoveryNet(const Configuration &config, const string &name)
  : Network(config, name),
    _mode(ACTIVE_INTERPOSER_4X4),
    _num_chiplets(4),
    _chiplet_size(16),
    _chiplet_k(4),
    _nop_latency(config.GetInt("nop_latency")),
    _nop_bw_scale(config.GetInt("nop_bw_scale")),
    _link_faults(config.GetInt("link_faults")),
    _fault_seed(config.GetInt("fault_seed")),
    _packet_packing(config.GetInt("ipdr_packet_packing") != 0)
{
  string t = config.GetStr("chiplet_topo");
  if (t == "active_interposer_4x4") _mode = ACTIVE_INTERPOSER_4X4;
  else if (t == "ipdr_2c_mesh_ring") _mode = IPDR_2C_MESH_RING;
  else if (t == "ipdr_4c_mesh_mesh") _mode = IPDR_4C_MESH_MESH;
  else if (t == "ipdr_4c_ring_mesh") _mode = IPDR_4C_RING_MESH;
  else _mode = ACTIVE_INTERPOSER_4X4;

  if (_nop_latency < 1) _nop_latency = 1;
  if (_nop_bw_scale < 1) _nop_bw_scale = 1;

  gChipletRecoveryNet = this;
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
}

void ChipletRecoveryNet::_ComputeSize(const Configuration &config)
{
  if (_mode == ACTIVE_INTERPOSER_4X4) {
    _num_chiplets = 4;
    _chiplet_k = 4;
    _chiplet_size = 16;
    _nodes = 64;
    _size = 80; // 64 chiplet routers + 16 interposer routers
    // Intra-chiplet links: 4 chiplets * 24 bidir = 96 bidir = 192 dir
    // Interposer links: 24 bidir = 48 dir
    // Vertical links: 16 bidir = 32 dir
    _channels = 192 + 48 + 32;
  } else if (_mode == IPDR_2C_MESH_RING) {
    _num_chiplets = 2;
    _chiplet_k = 4;
    _chiplet_size = 16;
    _nodes = 32;
    _size = 32;
    // Intra: 2 * 48 = 96 dir; D2D: 2 bidir = 4 dir
    _channels = 96 + 4;
  } else if (_mode == IPDR_4C_MESH_MESH) {
    _num_chiplets = 4;
    _chiplet_k = 4;
    _chiplet_size = 16;
    _nodes = 64;
    _size = 64;
    // Intra: 4 * 48 = 192 dir; D2D: 8 bidir = 16 dir
    _channels = 192 + 16;
  } else { // IPDR_4C_RING_MESH
    _num_chiplets = 4;
    _chiplet_k = 8;
    _chiplet_size = 8;
    _nodes = 32;
    _size = 32;
    // Intra: 4 * (8 bidir = 16 dir) = 64 dir; D2D: 8 bidir = 16 dir
    _channels = 64 + 16;
  }
}

void ChipletRecoveryNet::_AddBidirectionalLink(int u, int port_u, int v, int port_v,
                                               int &chan_idx, int latency,
                                               bool u_to_v_vup, bool u_to_v_vdown, bool is_d2d)
{
  int c_uv = chan_idx++;
  int c_vu = chan_idx++;
  assert(c_vu < _channels);

  _chan[c_uv]->SetLatency(latency);
  _chan_cred[c_uv]->SetLatency(latency);
  _chan[c_vu]->SetLatency(latency);
  _chan_cred[c_vu]->SetLatency(latency);

  // Store metadata (channels attached to routers after routers are created)
  _rinfo[u].port_peer[port_u] = v;
  _rinfo[u].port_is_vup[port_u] = u_to_v_vup;
  _rinfo[u].port_is_vdown[port_u] = u_to_v_vdown;
  _rinfo[u].port_is_d2d[port_u] = is_d2d;
  _rinfo[u].port_peer_chiplet[port_u] = _rinfo[v].chiplet_id;

  _rinfo[v].port_peer[port_v] = u;
  _rinfo[v].port_is_vup[port_v] = u_to_v_vdown;
  _rinfo[v].port_is_vdown[port_v] = u_to_v_vup;
  _rinfo[v].port_is_d2d[port_v] = is_d2d;
  _rinfo[v].port_peer_chiplet[port_v] = _rinfo[u].chiplet_id;

  _routers[u]->AddOutputChannel(_chan[c_uv], _chan_cred[c_uv]);
  _routers[v]->AddInputChannel(_chan[c_uv], _chan_cred[c_uv]);

  _routers[v]->AddOutputChannel(_chan[c_vu], _chan_cred[c_vu]);
  _routers[u]->AddInputChannel(_chan[c_vu], _chan_cred[c_vu]);
}

void ChipletRecoveryNet::_BuildNet(const Configuration &config)
{
  _rinfo.assign(_size, RouterInfo());
  _chiplet_boundaries.assign(_num_chiplets, vector<int>());

  // Effective NoP latency: Packet Packing & BW scaling reduce serialization/framing overhead
  // per IPDR Figs. 13, 14, 16: higher BW scale or packet packing lowers effective NoP transfer delay
  int eff_nop_lat = _nop_latency;
  if (_mode != ACTIVE_INTERPOSER_4X4) {
    if (_nop_bw_scale >= 4) eff_nop_lat = max(1, eff_nop_lat / 2);
    else if (_nop_bw_scale >= 2) eff_nop_lat = max(1, (eff_nop_lat * 3) / 4);
    if (_packet_packing) eff_nop_lat = max(1, eff_nop_lat - 2);
  }

  // Temporary edge list: (u, v, latency, u_to_v_vup, u_to_v_vdown, is_d2d)
  struct EdgeSpec {
    int u, v, lat;
    bool vup, vdown, d2d;
  };
  vector<EdgeSpec> edges;
  vector<int> port_count(_size, 0);

  if (_mode == ACTIVE_INTERPOSER_4X4) {
    // 64 chiplet routers (0..63)
    for (int cid = 0; cid < 4; ++cid) {
      int cx = cid % 2, cy = cid / 2;
      for (int ly = 0; ly < 4; ++ly) {
        for (int lx = 0; lx < 4; ++lx) {
          int r = cid * 16 + ly * 4 + lx;
          RouterInfo &ri = _rinfo[r];
          ri.id = r;
          ri.chiplet_id = cid;
          ri.is_interposer = false;
          ri.is_boundary = ((lx == 1 || lx == 3) && (ly == 1 || ly == 3));
          ri.is_root = false;
          ri.root_chiplet_id = cid;
          ri.x = lx;
          ri.y = ly;
          ri.cx = cx;
          ri.cy = cy;
          if (ri.is_boundary) _chiplet_boundaries[cid].push_back(r);
          // Intra-chiplet 4x4 mesh edges (add E and S once)
          if (lx + 1 < 4) edges.push_back({r, r + 1, 1, false, false, false});
          if (ly + 1 < 4) edges.push_back({r, r + 4, 1, false, false, false});
        }
      }
    }
    // 16 interposer routers (64..79)
    for (int iy = 0; iy < 4; ++iy) {
      for (int ix = 0; ix < 4; ++ix) {
        int r = 64 + iy * 4 + ix;
        int cx = ix / 2, cy = iy / 2;
        int cid = cy * 2 + cx;
        RouterInfo &ri = _rinfo[r];
        ri.id = r;
        ri.chiplet_id = -1;
        ri.is_interposer = true;
        ri.is_boundary = true;
        ri.is_root = ((ix % 2 == 0) && (iy % 2 == 0));
        ri.root_chiplet_id = cid;
        ri.x = ix;
        ri.y = iy;
        ri.cx = cx;
        ri.cy = cy;
        if (ix + 1 < 4) edges.push_back({r, r + 1, 1, false, false, false});
        if (iy + 1 < 4) edges.push_back({r, r + 4, 1, false, false, false});
        // Vertical link to boundary router inside chiplet cid
        int lx = (ix % 2) * 2 + 1;
        int ly = (iy % 2) * 2 + 1;
        int bound_r = cid * 16 + ly * 4 + lx;
        // u=interposer -> v=chiplet is vertical UP
        edges.push_back({r, bound_r, 1, true, false, false});
      }
    }
  } else if (_mode == IPDR_2C_MESH_RING) {
    for (int cid = 0; cid < 2; ++cid) {
      for (int ly = 0; ly < 4; ++ly) {
        for (int lx = 0; lx < 4; ++lx) {
          int r = cid * 16 + ly * 4 + lx;
          RouterInfo &ri = _rinfo[r];
          ri.id = r;
          ri.chiplet_id = cid;
          ri.is_interposer = false;
          ri.is_boundary = false;
          ri.is_root = false;
          ri.root_chiplet_id = cid;
          ri.x = lx;
          ri.y = ly;
          ri.cx = cid;
          ri.cy = 0;
          if (lx + 1 < 4) edges.push_back({r, r + 1, 1, false, false, false});
          if (ly + 1 < 4) edges.push_back({r, r + 4, 1, false, false, false});
        }
      }
    }
    // 2 D2D links between chiplet 0 (east edge) and chiplet 1 (west edge)
    int b0a = 0 * 16 + 1 * 4 + 3, b1a = 1 * 16 + 1 * 4 + 0;
    int b0b = 0 * 16 + 2 * 4 + 3, b1b = 1 * 16 + 2 * 4 + 0;
    edges.push_back({b0a, b1a, eff_nop_lat, false, false, true});
    edges.push_back({b0b, b1b, eff_nop_lat, false, false, true});
    _rinfo[b0a].is_boundary = _rinfo[b0b].is_boundary = true;
    _rinfo[b1a].is_boundary = _rinfo[b1b].is_boundary = true;
    _chiplet_boundaries[0].push_back(b0a); _chiplet_boundaries[0].push_back(b0b);
    _chiplet_boundaries[1].push_back(b1a); _chiplet_boundaries[1].push_back(b1b);
  } else if (_mode == IPDR_4C_MESH_MESH) {
    for (int cid = 0; cid < 4; ++cid) {
      int cx = cid % 2, cy = cid / 2;
      for (int ly = 0; ly < 4; ++ly) {
        for (int lx = 0; lx < 4; ++lx) {
          int r = cid * 16 + ly * 4 + lx;
          RouterInfo &ri = _rinfo[r];
          ri.id = r;
          ri.chiplet_id = cid;
          ri.is_interposer = false;
          ri.is_boundary = false;
          ri.is_root = false;
          ri.root_chiplet_id = cid;
          ri.x = lx;
          ri.y = ly;
          ri.cx = cx;
          ri.cy = cy;
          if (lx + 1 < 4) edges.push_back({r, r + 1, 1, false, false, false});
          if (ly + 1 < 4) edges.push_back({r, r + 4, 1, false, false, false});
        }
      }
    }
    // 8 D2D links (2 per adjacent chiplet pair: c0<->c1, c2<->c3, c0<->c2, c1<->c3)
    int d2d_pairs[8][2] = {
      {0*16 + 1*4 + 3, 1*16 + 1*4 + 0},
      {0*16 + 2*4 + 3, 1*16 + 2*4 + 0},
      {2*16 + 1*4 + 3, 3*16 + 1*4 + 0},
      {2*16 + 2*4 + 3, 3*16 + 2*4 + 0},
      {0*16 + 3*4 + 1, 2*16 + 0*4 + 1},
      {0*16 + 3*4 + 2, 2*16 + 0*4 + 2},
      {1*16 + 3*4 + 1, 3*16 + 0*4 + 1},
      {1*16 + 3*4 + 2, 3*16 + 0*4 + 2}
    };
    for (int i = 0; i < 8; ++i) {
      int u = d2d_pairs[i][0], v = d2d_pairs[i][1];
      edges.push_back({u, v, eff_nop_lat, false, false, true});
      if (!_rinfo[u].is_boundary) {
        _rinfo[u].is_boundary = true;
        _chiplet_boundaries[_rinfo[u].chiplet_id].push_back(u);
      }
      if (!_rinfo[v].is_boundary) {
        _rinfo[v].is_boundary = true;
        _chiplet_boundaries[_rinfo[v].chiplet_id].push_back(v);
      }
    }
  } else { // IPDR_4C_RING_MESH
    for (int cid = 0; cid < 4; ++cid) {
      int cx = cid % 2, cy = cid / 2;
      for (int i = 0; i < 8; ++i) {
        int r = cid * 8 + i;
        RouterInfo &ri = _rinfo[r];
        ri.id = r;
        ri.chiplet_id = cid;
        ri.is_interposer = false;
        ri.is_boundary = false;
        ri.is_root = false;
        ri.root_chiplet_id = cid;
        ri.x = i;
        ri.y = 0;
        ri.cx = cx;
        ri.cy = cy;
        int nxt = cid * 8 + ((i + 1) % 8);
        edges.push_back({r, nxt, 1, false, false, false});
      }
    }
    int d2d_pairs[8][2] = {
      {0*8 + 2, 1*8 + 6}, {0*8 + 3, 1*8 + 5},
      {2*8 + 2, 3*8 + 6}, {2*8 + 3, 3*8 + 5},
      {0*8 + 4, 2*8 + 0}, {0*8 + 5, 2*8 + 7},
      {1*8 + 4, 3*8 + 0}, {1*8 + 5, 3*8 + 7}
    };
    for (int i = 0; i < 8; ++i) {
      int u = d2d_pairs[i][0], v = d2d_pairs[i][1];
      edges.push_back({u, v, eff_nop_lat, false, false, true});
      if (!_rinfo[u].is_boundary) {
        _rinfo[u].is_boundary = true;
        _chiplet_boundaries[_rinfo[u].chiplet_id].push_back(u);
      }
      if (!_rinfo[v].is_boundary) {
        _rinfo[v].is_boundary = true;
        _chiplet_boundaries[_rinfo[v].chiplet_id].push_back(v);
      }
    }
  }

  // Count ports per router
  for (size_t i = 0; i < edges.size(); ++i) {
    port_count[edges[i].u]++;
    port_count[edges[i].v]++;
  }
  for (int r = 0; r < _size; ++r) {
    int local_p = (!_rinfo[r].is_interposer) ? 1 : 0;
    _rinfo[r].num_ports = port_count[r] + local_p;
    _rinfo[r].local_port = local_p ? port_count[r] : -1;
    _rinfo[r].port_peer.assign(_rinfo[r].num_ports, -1);
    _rinfo[r].port_is_d2d.assign(_rinfo[r].num_ports, false);
    _rinfo[r].port_is_vup.assign(_rinfo[r].num_ports, false);
    _rinfo[r].port_is_vdown.assign(_rinfo[r].num_ports, false);
    _rinfo[r].port_faulty.assign(_rinfo[r].num_ports, false);
    _rinfo[r].port_peer_chiplet.assign(_rinfo[r].num_ports, -1);

    ostringstream rname;
    rname << "router_" << r;
    _routers[r] = Router::NewRouter(config, this, rname.str(), r,
                                    _rinfo[r].num_ports, _rinfo[r].num_ports);
    _timed_modules.push_back(_routers[r]);
  }

  // Attach inter-router channels
  vector<int> cur_port(_size, 0);
  int chan_idx = 0;
  for (size_t i = 0; i < edges.size(); ++i) {
    int u = edges[i].u;
    int v = edges[i].v;
    int pu = cur_port[u]++;
    int pv = cur_port[v]++;
    _AddBidirectionalLink(u, pu, v, pv, chan_idx, edges[i].lat,
                          edges[i].vup, edges[i].vdown, edges[i].d2d);
  }
  assert(chan_idx == _channels);

  // Attach injection / ejection channels to chiplet routers (0.._nodes-1)
  for (int n = 0; n < _nodes; ++n) {
    _inject[n]->SetLatency(1);
    _inject_cred[n]->SetLatency(1);
    _eject[n]->SetLatency(1);
    _eject_cred[n]->SetLatency(1);
    _routers[n]->AddInputChannel(_inject[n], _inject_cred[n]);
    _routers[n]->AddOutputChannel(_eject[n], _eject_cred[n]);
  }

  // Inject vertical link or D2D NoP link faults (preserving connectivity)
  if (_link_faults > 0) {
    int faults_applied = 0;
    if (_mode == ACTIVE_INTERPOSER_4X4) {
      // Pick up to _link_faults vertical links (at most 1-2 per chiplet so all chiplets remain connected)
      // Deterministic pattern by fault_seed: fault 1 link per chiplet in round-robin
      for (int pass = 0; pass < 3 && faults_applied < _link_faults; ++pass) {
        for (int cid = 0; cid < 4 && faults_applied < _link_faults; ++cid) {
          int idx = (pass + _fault_seed + cid) % 4;
          int bound_r = _chiplet_boundaries[cid][idx];
          for (int p = 0; p < _rinfo[bound_r].num_ports; ++p) {
            if (_rinfo[bound_r].port_is_vdown[p] && !_rinfo[bound_r].port_faulty[p]) {
              int inter_r = _rinfo[bound_r].port_peer[p];
              _rinfo[bound_r].port_faulty[p] = true;
              _routers[bound_r]->OutChannelFault(p, true);
              for (int ip = 0; ip < _rinfo[inter_r].num_ports; ++ip) {
                if (_rinfo[inter_r].port_peer[ip] == bound_r) {
                  _rinfo[inter_r].port_faulty[ip] = true;
                  _routers[inter_r]->OutChannelFault(ip, true);
                  break;
                }
              }
              ++faults_applied;
              break;
            }
          }
        }
      }
    } else if (_mode == IPDR_4C_MESH_MESH || _mode == IPDR_4C_RING_MESH) {
      // Fault 1 of the 2 redundant D2D links per adjacent chiplet pair (up to 4 faults, keeps 2x2 chiplet mesh connected!)
      int pair_cnt[4][4] = {{0}};
      for (int r = 0; r < _size && faults_applied < _link_faults; ++r) {
        for (int p = 0; p < _rinfo[r].num_ports && faults_applied < _link_faults; ++p) {
          if (_rinfo[r].port_is_d2d[p] && !_rinfo[r].port_faulty[p]) {
            int peer = _rinfo[r].port_peer[p];
            int c1 = _rinfo[r].chiplet_id;
            int c2 = _rinfo[peer].chiplet_id;
            if (c1 < c2 && pair_cnt[c1][c2] == 0) {
              pair_cnt[c1][c2] = 1;
              _rinfo[r].port_faulty[p] = true;
              _routers[r]->OutChannelFault(p, true);
              for (int pp = 0; pp < _rinfo[peer].num_ports; ++pp) {
                if (_rinfo[peer].port_peer[pp] == r) {
                  _rinfo[peer].port_faulty[pp] = true;
                  _routers[peer]->OutChannelFault(pp, true);
                  break;
                }
              }
              ++faults_applied;
            }
          }
        }
      }
    }
  }
}

int ChipletRecoveryNet::NextHopIntraChiplet(int cur_r, int target_r) const
{
  const RouterInfo &cur = _rinfo[cur_r];
  const RouterInfo &tgt = _rinfo[target_r];
  if (cur_r == target_r) return cur.local_port;

  if (_mode == IPDR_4C_RING_MESH) {
    int cw_dist = (tgt.x - cur.x + 8) % 8;
    int ccw_dist = (cur.x - tgt.x + 8) % 8;
    int desired_x = (cw_dist <= ccw_dist) ? ((cur.x + 1) % 8) : ((cur.x + 7) % 8);
    int desired_r = cur.chiplet_id * 8 + desired_x;
    for (int p = 0; p < cur.num_ports; ++p) {
      if (cur.port_peer[p] == desired_r && !cur.port_faulty[p]) return p;
    }
  } else {
    // XY routing inside 4x4 mesh chiplet
    int nx = cur.x, ny = cur.y;
    if (cur.x != tgt.x) nx += (tgt.x > cur.x) ? 1 : -1;
    else if (cur.y != tgt.y) ny += (tgt.y > cur.y) ? 1 : -1;
    int desired_r = cur.chiplet_id * 16 + ny * 4 + nx;
    for (int p = 0; p < cur.num_ports; ++p) {
      if (cur.port_peer[p] == desired_r && !cur.port_faulty[p]) return p;
    }
  }
  return cur.local_port;
}

int ChipletRecoveryNet::NextHopInterposer(int cur_r, int target_interposer_r) const
{
  const RouterInfo &cur = _rinfo[cur_r];
  const RouterInfo &tgt = _rinfo[target_interposer_r];
  int nx = cur.x, ny = cur.y;
  if (cur.x != tgt.x) nx += (tgt.x > cur.x) ? 1 : -1;
  else if (cur.y != tgt.y) ny += (tgt.y > cur.y) ? 1 : -1;
  int desired_r = 64 + ny * 4 + nx;
  for (int p = 0; p < cur.num_ports; ++p) {
    if (cur.port_peer[p] == desired_r && !cur.port_faulty[p]) return p;
  }
  return 0;
}

int ChipletRecoveryNet::InterposerRouterForBoundary(int bound_r) const
{
  const RouterInfo &ri = _rinfo[bound_r];
  for (int p = 0; p < ri.num_ports; ++p) {
    if (ri.port_is_vdown[p] && !ri.port_faulty[p]) return ri.port_peer[p];
  }
  return -1;
}

int ChipletRecoveryNet::NextChipletXY(int cur_cid, int dst_cid) const
{
  if (_mode == IPDR_2C_MESH_RING) return dst_cid;
  int cx = cur_cid % 2, cy = cur_cid / 2;
  int dx = dst_cid % 2, dy = dst_cid / 2;
  if (cx != dx) return cy * 2 + dx;
  return dy * 2 + cx;
}

int ChipletRecoveryNet::FindD2DPortToChiplet(int bound_r, int next_chiplet) const
{
  const RouterInfo &ri = _rinfo[bound_r];
  for (int p = 0; p < ri.num_ports; ++p) {
    if (ri.port_is_d2d[p] && !ri.port_faulty[p] && ri.port_peer_chiplet[p] == next_chiplet) {
      return p;
    }
  }
  return -1;
}

int ChipletRecoveryNet::SelectBoundaryRouter(int cur_r, int dst_chiplet,
                                             bool avoid_faults, bool congestion_aware) const
{
  const RouterInfo &cur = _rinfo[cur_r];
  int cid = cur.chiplet_id;
  const vector<int> &bounds = _chiplet_boundaries[cid];
  int best_r = -1;
  int best_score = 1e9;

  int next_cid = (_mode == ACTIVE_INTERPOSER_4X4) ? dst_chiplet : NextChipletXY(cid, dst_chiplet);

  for (size_t i = 0; i < bounds.size(); ++i) {
    int br = bounds[i];
    bool has_healthy = false;
    int port_cong = 0;
    for (int p = 0; p < _rinfo[br].num_ports; ++p) {
      bool match = false;
      if (_mode == ACTIVE_INTERPOSER_4X4) match = _rinfo[br].port_is_vdown[p];
      else match = (_rinfo[br].port_is_d2d[p] && _rinfo[br].port_peer_chiplet[p] == next_cid);
      if (match && (!avoid_faults || !_rinfo[br].port_faulty[p])) {
        has_healthy = true;
        if (congestion_aware) {
          port_cong = _routers[br]->GetUsedCredit(p);
        }
        break;
      }
    }
    if (!has_healthy) continue;
    int dist = (_mode == IPDR_4C_RING_MESH)
                 ? min((_rinfo[br].x - cur.x + 8) % 8, (cur.x - _rinfo[br].x + 8) % 8)
                 : (abs(_rinfo[br].x - cur.x) + abs(_rinfo[br].y - cur.y));
    int score = dist * 2 + (congestion_aware ? port_cong : 0);
    if (score < best_score) {
      best_score = score;
      best_r = br;
    }
  }
  if (best_r < 0 && !bounds.empty()) best_r = bounds[0];
  return best_r;
}

// ============================================================================
// Routing Functions for ChipletRecoveryNet
// ============================================================================

static void chiplet_route_core(const Router *r, const Flit *f, int in_channel,
                               OutputSet *outputs, bool inject,
                               int mode_flag)
{
  // mode_flag:
  // 0 = XY (unrestricted: Steered Bubble / UPP / IPDR normal mode)
  // 1 = MTR / Composable (boundary turn restriction -> forces single designated exit/entry boundary to break cycles)
  // 2 = DeFT (2-VN/VC separation + congestion-aware healthy VL/D2D selection)
  // 3 = VDA (strict VC escalation on every chiplet boundary crossing)
  // 4 = RC (Remote Control: outbound packets restricted to upper VC half; intra-chiplet uses lower VC half)
  outputs->Clear();
  int vcs = gNumVCs;
  ChipletRecoveryNet *net = gChipletRecoveryNet;
  assert(net);

  // Respect hidden recovery VC if IPDR is active
  int hidden_vc = -1;
  if (r) {
    const IQRouter *iq = dynamic_cast<const IQRouter *>(r);
    if (iq) hidden_vc = iq->GetHiddenRecoveryVC();
  } else if (net->GetRecoveryManager()) {
    hidden_vc = net->GetRecoveryManager()->GetHiddenRecoveryVC();
  }
  int eff_vcs = (hidden_vc >= 0) ? hidden_vc : vcs;

  int vc_begin = 0;
  int vc_end = eff_vcs - 1;

  if (inject) {
    outputs->AddRange(-1, vc_begin, vc_end);
    return;
  }

  int cur_r = r->GetID();
  int dst = f->dest;
  const ChipletRecoveryNet::RouterInfo &cur = net->GetRouterInfo(cur_r);
  const ChipletRecoveryNet::RouterInfo &dst_ri = net->GetRouterInfo(dst);

  // If at destination router -> eject!
  if (cur_r == dst) {
    outputs->AddRange(cur.local_port, vc_begin, vc_end);
    return;
  }

  // VC partitioning for DeFT (2), VDA (3), RC (4)
  int half = max(1, eff_vcs / 2);
  if (mode_flag == 2) {
    // DeFT: Outbound/Interposer on VN0 [0..half-1], Destination chiplet inbound on VN1 [half..eff_vcs-1]
    if (!cur.is_interposer && cur.chiplet_id == dst_ri.chiplet_id &&
        net->GetRouterInfo(f->src).chiplet_id != dst_ri.chiplet_id) {
      vc_begin = half;
      vc_end = eff_vcs - 1;
    } else {
      vc_begin = 0;
      vc_end = half - 1;
    }
  } else if (mode_flag == 3) {
    // VDA: escalate VC per chiplet hop (strictly conservative global VC allocation)
    int src_c = net->GetRouterInfo(f->src).chiplet_id;
    int dst_c = dst_ri.chiplet_id;
    if (cur.chiplet_id == src_c && src_c != dst_c) {
      vc_begin = 0;
      vc_end = max(0, half - 1);
    } else if (cur.chiplet_id == dst_c && src_c != dst_c) {
      vc_begin = half;
      vc_end = eff_vcs - 1;
    } else if (cur.chiplet_id != src_c && cur.chiplet_id != dst_c) {
      // Intermediate chiplet in 4-chiplet 2-hop NoP
      vc_begin = min(eff_vcs - 1, max(1, half - 1));
      vc_end = min(eff_vcs - 1, half);
    }
  } else if (mode_flag == 4) {
    // RC (Remote Control): reserve top VC(s) for outbound/cross-chiplet traffic
    int src_c = net->GetRouterInfo(f->src).chiplet_id;
    int dst_c = dst_ri.chiplet_id;
    if (src_c != dst_c && cur.chiplet_id != dst_c) {
      vc_begin = half;
      vc_end = eff_vcs - 1;
    } else {
      vc_begin = 0;
      vc_end = max(0, half - 1);
    }
  }

  int out_port = -1;

  if (net->GetMode() == ChipletRecoveryNet::ACTIVE_INTERPOSER_4X4) {
    if (!cur.is_interposer) {
      if (cur.chiplet_id == dst_ri.chiplet_id) {
        out_port = net->NextHopIntraChiplet(cur_r, dst);
      } else {
        // Need to exit to active interposer
        int target_br = -1;
        if (mode_flag == 1) {
          // MTR: boundary turn restriction forces exit through deterministic corner boundary
          // (increases path length & creates boundary hotspots, matching MTR behavior!)
          const vector<int> &bnds = net->GetChipletBoundaries(cur.chiplet_id);
          for (size_t i = 0; i < bnds.size(); ++i) {
            if (net->InterposerRouterForBoundary(bnds[i]) >= 0) {
              target_br = bnds[i];
              break;
            }
          }
        } else {
          bool cong_aware = (mode_flag == 2);
          target_br = net->SelectBoundaryRouter(cur_r, dst_ri.chiplet_id, true, cong_aware);
        }
        if (cur_r == target_br) {
          for (int p = 0; p < cur.num_ports; ++p) {
            if (cur.port_is_vdown[p] && !cur.port_faulty[p]) {
              out_port = p;
              break;
            }
          }
        }
        if (out_port < 0 && target_br >= 0) {
          out_port = net->NextHopIntraChiplet(cur_r, target_br);
        }
      }
    } else {
      // Currently on active interposer
      if (cur.root_chiplet_id == dst_ri.chiplet_id) {
        // Check if our vertical UP link is healthy and (for MTR) allowed
        int up_port = -1;
        for (int p = 0; p < cur.num_ports; ++p) {
          if (cur.port_is_vup[p] && !cur.port_faulty[p]) {
            up_port = p;
            break;
          }
        }
        // For MTR: only enter destination chiplet via the designated non-conflicting boundary
        if (mode_flag == 1) {
          const vector<int> &bnds = net->GetChipletBoundaries(dst_ri.chiplet_id);
          int entry_br = -1;
          for (int i = (int)bnds.size() - 1; i >= 0; --i) {
            if (net->InterposerRouterForBoundary(bnds[i]) >= 0) {
              entry_br = bnds[i];
              break;
            }
          }
          int entry_inter = (entry_br >= 0) ? net->InterposerRouterForBoundary(entry_br) : cur_r;
          if (cur_r == entry_inter && up_port >= 0) {
            out_port = up_port;
          } else if (entry_inter >= 0) {
            out_port = net->NextHopInterposer(cur_r, entry_inter);
          }
        } else if (up_port >= 0) {
          out_port = up_port;
        } else {
          // Our vertical UP link is faulty! Route on interposer to a healthy vertical link in dst chiplet
          const vector<int> &bnds = net->GetChipletBoundaries(dst_ri.chiplet_id);
          int best_inter = -1;
          for (size_t i = 0; i < bnds.size(); ++i) {
            int ir = net->InterposerRouterForBoundary(bnds[i]);
            if (ir >= 0) { best_inter = ir; break; }
          }
          if (best_inter >= 0) out_port = net->NextHopInterposer(cur_r, best_inter);
        }
      } else {
        // Route on interposer toward destination chiplet's closest healthy interposer router
        int dst_br = net->SelectBoundaryRouter(dst, dst_ri.chiplet_id, true, false);
        int target_inter = net->InterposerRouterForBoundary(dst_br);
        if (target_inter < 0) {
          const vector<int> &bnds = net->GetChipletBoundaries(dst_ri.chiplet_id);
          for (size_t i = 0; i < bnds.size(); ++i) {
            target_inter = net->InterposerRouterForBoundary(bnds[i]);
            if (target_inter >= 0) break;
          }
        }
        if (target_inter >= 0) {
          out_port = net->NextHopInterposer(cur_r, target_inter);
        }
      }
    }
  } else {
    // IPDR passive/bridge topologies (direct chiplet-to-chiplet D2D links, no interposer)
    if (cur.chiplet_id == dst_ri.chiplet_id) {
      out_port = net->NextHopIntraChiplet(cur_r, dst);
    } else {
      int next_cid = net->NextChipletXY(cur.chiplet_id, dst_ri.chiplet_id);
      int d2d_p = net->FindD2DPortToChiplet(cur_r, next_cid);
      if (d2d_p >= 0 && (mode_flag != 1 || cur.y <= 1 || cur.x <= 2)) {
        out_port = d2d_p;
      } else {
        // Route inside current chiplet to a boundary router with a healthy D2D link to next_cid
        int target_br = -1;
        if (mode_flag == 1) {
          // Composable / MTR: restrict boundary turn by forcing first available boundary router
          const vector<int> &bnds = net->GetChipletBoundaries(cur.chiplet_id);
          for (size_t i = 0; i < bnds.size(); ++i) {
            if (net->FindD2DPortToChiplet(bnds[i], next_cid) >= 0) {
              target_br = bnds[i];
              break;
            }
          }
        } else {
          target_br = net->SelectBoundaryRouter(cur_r, dst_ri.chiplet_id, true, (mode_flag == 2));
        }
        if (target_br == cur_r && d2d_p >= 0) {
          out_port = d2d_p;
        } else if (target_br >= 0) {
          out_port = net->NextHopIntraChiplet(cur_r, target_br);
        }
      }
    }
  }

  if (out_port < 0) out_port = 0;
  outputs->AddRange(out_port, vc_begin, vc_end);
}

void xy_chiplet_recovery(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  chiplet_route_core(r, f, in_channel, outputs, inject, 0);
}

void mtr_chiplet_recovery(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  chiplet_route_core(r, f, in_channel, outputs, inject, 1);
}

void deft_chiplet_recovery(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  chiplet_route_core(r, f, in_channel, outputs, inject, 2);
}

void vda_chiplet_recovery(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  chiplet_route_core(r, f, in_channel, outputs, inject, 3);
}

void rc_chiplet_recovery(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  chiplet_route_core(r, f, in_channel, outputs, inject, 4);
}

void ChipletRecoveryNet::RegisterRoutingFunctions()
{
  gRoutingFunctionMap["xy_chiplet_recovery"] = &xy_chiplet_recovery;
  gRoutingFunctionMap["mtr_chiplet_recovery"] = &mtr_chiplet_recovery;
  gRoutingFunctionMap["deft_chiplet_recovery"] = &deft_chiplet_recovery;
  gRoutingFunctionMap["vda_chiplet_recovery"] = &vda_chiplet_recovery;
  gRoutingFunctionMap["rc_chiplet_recovery"] = &rc_chiplet_recovery;
}

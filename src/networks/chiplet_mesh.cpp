#include "booksim.hpp"
#include "chiplet_mesh.hpp"
#include "traffic.hpp"

#include <algorithm>
#include <cassert>
#include <cstdlib>
#include <limits>
#include <queue>
#include <sstream>
#include <utility>
#include <vector>

using namespace std;

int gChipletNum = 0;
int gChipletK = 0;
int gBoundaryRouters = 0;
int gInterposerK = 0;
int gChipletNodesPerChiplet = 0;
int gChipletRoutersPerChiplet = 0;
int gInterposerRouters = 0;
int gBoundaryPlacementMode = 0; // 0 = corners, 1 = top_edge

namespace {

// Precomputed flat Up*/Down* routing tables:
// gUpDownNextPort[phase][cur_router][dest_router] -> output port
// gUpDownNextPhase[phase][cur_router][dest_router] -> next phase (0=UP, 1=DOWN)
vector<vector<vector<int> > > gUpDownNextPort;
vector<vector<vector<int> > > gUpDownNextPhase;

struct _AdjEdge {
  int nbr;
  int port;
};

void _BuildUpDownTables(int total_routers, int chiplets, int chiplet_k,
                        int boundary_routers, int interposer_k)
{
  const int r_per_c = chiplet_k * chiplet_k;
  const int interposer_base = chiplets * r_per_c;
  const int interposer_r = interposer_k * interposer_k;

  vector<vector<_AdjEdge> > adj(total_routers);

  // Intra-chiplet 2D mesh edges (no wrap-around)
  for (int c = 0; c < chiplets; ++c) {
    for (int l = 0; l < r_per_c; ++l) {
      int u = c * r_per_c + l;
      int x = l % chiplet_k;
      int y = l / chiplet_k;
      if (x + 1 < chiplet_k) adj[u].push_back({c * r_per_c + (y * chiplet_k + x + 1), 0});
      if (x - 1 >= 0)        adj[u].push_back({c * r_per_c + (y * chiplet_k + x - 1), 1});
      if (y + 1 < chiplet_k) adj[u].push_back({c * r_per_c + ((y + 1) * chiplet_k + x), 2});
      if (y - 1 >= 0)        adj[u].push_back({c * r_per_c + ((y - 1) * chiplet_k + x), 3});
    }
  }

  // Interposer 2D mesh edges (no wrap-around)
  for (int idx = 0; idx < interposer_r; ++idx) {
    int u = interposer_base + idx;
    int x = idx % interposer_k;
    int y = idx / interposer_k;
    if (x + 1 < interposer_k) adj[u].push_back({interposer_base + (y * interposer_k + x + 1), 0});
    if (x - 1 >= 0)           adj[u].push_back({interposer_base + (y * interposer_k + x - 1), 1});
    if (y + 1 < interposer_k) adj[u].push_back({interposer_base + ((y + 1) * interposer_k + x), 2});
    if (y - 1 >= 0)           adj[u].push_back({interposer_base + ((y - 1) * interposer_k + x), 3});
  }

  // Vertical links (VL)
  for (int c = 0; c < chiplets; ++c) {
    for (int b = 0; b < boundary_routers; ++b) {
      int local = (gBoundaryPlacementMode == 1)
          ? (boundary_routers == 1 ? 0 : b * (chiplet_k - 1) / (boundary_routers - 1))
          : (boundary_routers == 4
                 ? (b == 0 ? 0 : (b == 1 ? chiplet_k - 1 : (b == 2 ? (chiplet_k - 1) * chiplet_k : chiplet_k * chiplet_k - 1)))
                 : 0);
      int cu = c * r_per_c + local;
      int iu = interposer_base + c * boundary_routers + b;
      adj[cu].push_back({iu, 5});
      adj[iu].push_back({cu, 4});
    }
  }

  // BFS from root = center of interposer to assign strict Up*/Down* rank (dist, id)
  int root = interposer_base + (interposer_k / 2) * interposer_k + (interposer_k / 2);
  vector<int> level(total_routers, -1);
  queue<int> q;
  level[root] = 0;
  q.push(root);
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (size_t i = 0; i < adj[u].size(); ++i) {
      int v = adj[u][i].nbr;
      if (level[v] == -1) {
        level[v] = level[u] + 1;
        q.push(v);
      }
    }
  }

  auto is_up = [&](int u, int v) -> bool {
    if (level[v] != level[u]) return level[v] < level[u];
    return v < u;
  };

  // Build reverse transitions for 2-phase (phase 0=UP allowed, phase 1=DOWN only)
  // State id = phase * total_routers + u
  const int num_states = 2 * total_routers;
  struct RevEdge { int from_state; int port; int to_phase; };
  vector<vector<RevEdge> > rev(num_states);
  for (int u = 0; u < total_routers; ++u) {
    for (size_t i = 0; i < adj[u].size(); ++i) {
      int v = adj[u][i].nbr;
      int port = adj[u][i].port;
      if (is_up(u, v)) {
        // Only valid in phase 0 -> stays in phase 0
        rev[0 * total_routers + v].push_back({0 * total_routers + u, port, 0});
      } else {
        // DOWN edge: valid from phase 0 -> phase 1, and from phase 1 -> phase 1
        rev[1 * total_routers + v].push_back({0 * total_routers + u, port, 1});
        rev[1 * total_routers + v].push_back({1 * total_routers + u, port, 1});
      }
    }
  }

  gUpDownNextPort.assign(2, vector<vector<int> >(total_routers, vector<int>(total_routers, -1)));
  gUpDownNextPhase.assign(2, vector<vector<int> >(total_routers, vector<int>(total_routers, 0)));

  for (int dst = 0; dst < total_routers; ++dst) {
    vector<int> dist(num_states, -1);
    queue<int> bq;
    // Target can be reached in either phase 0 or phase 1
    dist[0 * total_routers + dst] = 0;
    dist[1 * total_routers + dst] = 0;
    bq.push(0 * total_routers + dst);
    bq.push(1 * total_routers + dst);

    while (!bq.empty()) {
      int cur_s = bq.front();
      bq.pop();
      for (size_t i = 0; i < rev[cur_s].size(); ++i) {
        int prev_s = rev[cur_s][i].from_state;
        if (dist[prev_s] == -1) {
          dist[prev_s] = dist[cur_s] + 1;
          int ph = prev_s / total_routers;
          int u = prev_s % total_routers;
          gUpDownNextPort[ph][u][dst] = rev[cur_s][i].port;
          gUpDownNextPhase[ph][u][dst] = rev[cur_s][i].to_phase;
          bq.push(prev_s);
        }
      }
    }
  }
}

int _ChipletChannelBase(int chiplet, int local_router)
{
  return 4 * (chiplet * gChipletRoutersPerChiplet + local_router);
}

int _InterposerChannelBase(int index)
{
  return 4 * gChipletNum * gChipletRoutersPerChiplet + 4 * index;
}

int _LocalX(int router, int k)
{
  return router % k;
}

int _LocalY(int router, int k)
{
  return router / k;
}

int _ManhattanDist(int a, int b, int k)
{
  return abs(_LocalX(a, k) - _LocalX(b, k)) + abs(_LocalY(a, k) - _LocalY(b, k));
}

int _BoundaryLocalRouter(int boundary, int k, int count)
{
  assert(count > 0);
  assert(boundary >= 0 && boundary < count);

  if (gBoundaryPlacementMode == 1) {
    // top_edge: evenly spread along y=0 (for count == k, covers every column x=0..k-1)
    assert(count <= k);
    if (count == 1) {
      return 0;
    }
    return boundary * (k - 1) / (count - 1);
  }

  // corners / perimeter placement
  assert(count <= 4 * (k - 1));
  if (count == 1) {
    return 0;
  }
  if (count == 4) {
    static const int corners[4] = {0, 1, 2, 3};
    switch (corners[boundary]) {
      case 0: return 0;                 // (0, 0)
      case 1: return k - 1;             // (k-1, 0)
      case 2: return (k - 1) * k;       // (0, k-1)
      default: return k * k - 1;        // (k-1, k-1)
    }
  }

  const int perimeter = 4 * (k - 1);
  const int position = boundary * (perimeter - 1) / (count - 1);
  if (position < k) {
    return position;
  }
  if (position < 2 * k - 1) {
    return (position - k + 1) * k + (k - 1);
  }
  if (position < 3 * k - 2) {
    const int x = k - 2 - (position - (2 * k - 1));
    return (k - 1) * k + x;
  }
  return (k - 2 - (position - (3 * k - 2))) * k;
}

bool _IsBoundaryLocalRouter(int local_router)
{
  for (int b = 0; b < gBoundaryRouters; ++b) {
    if (_BoundaryLocalRouter(b, gChipletK, gBoundaryRouters) == local_router) {
      return true;
    }
  }
  return false;
}

int _NearestBoundaryIndex(int local_router)
{
  int best_b = 0;
  int best_dist = numeric_limits<int>::max();
  for (int b = 0; b < gBoundaryRouters; ++b) {
    int br = _BoundaryLocalRouter(b, gChipletK, gBoundaryRouters);
    int d = _ManhattanDist(local_router, br, gChipletK);
    if (d < best_dist) {
      best_dist = d;
      best_b = b;
    }
  }
  return best_b;
}

void _SetLatency(FlitChannel *channel, CreditChannel *credit, int latency)
{
  channel->SetLatency(latency);
  credit->SetLatency(latency);
}

void _VcRange(const Flit *f, int *begin, int *end)
{
  *begin = 0;
  *end = gNumVCs - 1;
  if (f->type == Flit::READ_REQUEST) {
    *begin = gReadReqBeginVC;
    *end = gReadReqEndVC;
  } else if (f->type == Flit::WRITE_REQUEST) {
    *begin = gWriteReqBeginVC;
    *end = gWriteReqEndVC;
  } else if (f->type == Flit::READ_REPLY) {
    *begin = gReadReplyBeginVC;
    *end = gReadReplyEndVC;
  } else if (f->type == Flit::WRITE_REPLY) {
    *begin = gWriteReplyBeginVC;
    *end = gWriteReplyEndVC;
  }
}

// Port convention for chiplet routers:
//   0 = +X (East), 1 = -X (West), 2 = +Y (South), 3 = -Y (North),
//   4 = Local eject/inject, 5 = Vertical Link (VL) to interposer (boundary only).
// Port convention for interposer routers:
//   0 = +X, 1 = -X, 2 = +Y, 3 = -Y, 4 = Vertical Link (VL) up to chiplet.
int _LocalMeshNext(int current, int destination, int k)
{
  if (current == destination) {
    return 4;
  }

  const int current_x = _LocalX(current, k);
  const int current_y = _LocalY(current, k);
  const int destination_x = _LocalX(destination, k);
  const int destination_y = _LocalY(destination, k);

  if (current_x != destination_x) {
    return current_x < destination_x ? 0 : 1;
  }
  return current_y < destination_y ? 2 : 3;
}

void _AddRoute(OutputSet *outputs, int port, int begin, int end)
{
  outputs->Clear();
  outputs->AddRange(port, begin, end);
}

} // namespace

ChipletMesh::ChipletMesh(const Configuration &config, const string &name)
  : Network(config, name),
    _chiplets(0), _chiplet_k(0), _boundary_routers(0),
    _interposer_k(0), _interposer_latency(0),
    _nodes_per_chiplet(0), _routers_per_chiplet(0),
    _interposer_routers(0)
{
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
}

ChipletMesh::~ChipletMesh()
{
}

void ChipletMesh::_ComputeSize(const Configuration &config)
{
  _chiplets = config.GetInt("chiplet");
  _chiplet_k = config.GetInt("chiplet_k");
  _boundary_routers = config.GetInt("boundary_routers");
  _interposer_k = config.GetInt("interposer_k");
  _interposer_latency = config.GetInt("interposer_latency");
  _boundary_placement = config.GetStr("boundary_placement");

  gBoundaryPlacementMode = (_boundary_placement == "top_edge") ? 1 : 0;

  assert(_chiplets > 0);
  assert(_chiplet_k > 1);
  assert(_boundary_routers > 0);
  assert(_boundary_routers <= 4 * (_chiplet_k - 1));
  assert(_interposer_k > 1);
  assert(_interposer_latency > 0);

  _nodes_per_chiplet = _chiplet_k * _chiplet_k;
  _routers_per_chiplet = _nodes_per_chiplet;
  _interposer_routers = _interposer_k * _interposer_k;

  // Every boundary router has one dedicated interposer router.
  assert(_interposer_routers == _chiplets * _boundary_routers);

  _size = _chiplets * _routers_per_chiplet + _interposer_routers;
  _nodes = _chiplets * _nodes_per_chiplet;
  _channels =
      _chiplets * 4 * _routers_per_chiplet +
      4 * _interposer_routers +
      2 * _chiplets * _boundary_routers;

  gChipletNum = _chiplets;
  gChipletK = _chiplet_k;
  gBoundaryRouters = _boundary_routers;
  gInterposerK = _interposer_k;
  gChipletNodesPerChiplet = _nodes_per_chiplet;
  gChipletRoutersPerChiplet = _routers_per_chiplet;
  gInterposerRouters = _interposer_routers;

  gTrafficChipletRanges.clear();
  for (int c = 0; c < _chiplets; ++c) {
    gTrafficChipletRanges.push_back(
        make_pair(c * _nodes_per_chiplet, (c + 1) * _nodes_per_chiplet - 1));
  }
}

void ChipletMesh::_BuildNet(const Configuration &config)
{
  // 1. Instantiate all chiplet routers (do not bind channels yet so port indices
  //    stay strictly: 0=+X, 1=-X, 2=+Y, 3=-Y, 4=local, 5=VL).
  for (int chiplet = 0; chiplet < _chiplets; ++chiplet) {
    for (int local = 0; local < _routers_per_chiplet; ++local) {
      const int id = ChipletRouter(chiplet, local);
      const bool boundary = _IsBoundaryLocalRouter(local);
      const int ports = boundary ? 6 : 5;

      ostringstream name;
      name << "chiplet_" << chiplet << "_router_"
           << _LocalY(local, _chiplet_k) << "_"
           << _LocalX(local, _chiplet_k);
      _routers[id] = Router::NewRouter(config, this, name.str(), id,
                                       ports, ports);
      _timed_modules.push_back(_routers[id]);
    }
  }

  // 2. Instantiate all interposer routers (ports: 0=+X, 1=-X, 2=+Y, 3=-Y, 4=VL).
  for (int index = 0; index < _interposer_routers; ++index) {
    const int id = InterposerRouter(index);
    ostringstream name;
    name << "interposer_router_"
         << _LocalY(index, _interposer_k) << "_"
         << _LocalX(index, _interposer_k);
    _routers[id] = Router::NewRouter(config, this, name.str(), id, 5, 5);
    _timed_modules.push_back(_routers[id]);
  }

  // 3. Connect intra-chiplet mesh channels (ports 0..3) and local inject/eject (port 4).
  for (int chiplet = 0; chiplet < _chiplets; ++chiplet) {
    for (int local = 0; local < _routers_per_chiplet; ++local) {
      const int x = _LocalX(local, _chiplet_k);
      const int y = _LocalY(local, _chiplet_k);
      const int id = ChipletRouter(chiplet, local);
      const int base = _ChipletChannelBase(chiplet, local);

      const int right = ((x + 1) % _chiplet_k) + y * _chiplet_k;
      const int left = ((x + _chiplet_k - 1) % _chiplet_k) + y * _chiplet_k;
      const int up = x + ((y + 1) % _chiplet_k) * _chiplet_k;
      const int down = x + ((y + _chiplet_k - 1) % _chiplet_k) * _chiplet_k;

      _SetLatency(_chan[base], _chan_cred[base], 1);
      _SetLatency(_chan[base + 1], _chan_cred[base + 1], 1);
      _SetLatency(_chan[base + 2], _chan_cred[base + 2], 1);
      _SetLatency(_chan[base + 3], _chan_cred[base + 3], 1);

      _routers[id]->AddInputChannel(_chan[_ChipletChannelBase(chiplet, right) + 1],
                                    _chan_cred[_ChipletChannelBase(chiplet, right) + 1]);
      _routers[id]->AddInputChannel(_chan[_ChipletChannelBase(chiplet, left) + 0],
                                    _chan_cred[_ChipletChannelBase(chiplet, left) + 0]);
      _routers[id]->AddInputChannel(_chan[_ChipletChannelBase(chiplet, up) + 3],
                                    _chan_cred[_ChipletChannelBase(chiplet, up) + 3]);
      _routers[id]->AddInputChannel(_chan[_ChipletChannelBase(chiplet, down) + 2],
                                    _chan_cred[_ChipletChannelBase(chiplet, down) + 2]);

      _routers[id]->AddOutputChannel(_chan[base], _chan_cred[base]);
      _routers[id]->AddOutputChannel(_chan[base + 1], _chan_cred[base + 1]);
      _routers[id]->AddOutputChannel(_chan[base + 2], _chan_cred[base + 2]);
      _routers[id]->AddOutputChannel(_chan[base + 3], _chan_cred[base + 3]);

      // Port 4: local inject/eject
      const int node_id = chiplet * _nodes_per_chiplet + local;
      _routers[id]->AddInputChannel(_inject[node_id], _inject_cred[node_id]);
      _routers[id]->AddOutputChannel(_eject[node_id], _eject_cred[node_id]);
      _SetLatency(_inject[node_id], _inject_cred[node_id], 1);
      _SetLatency(_eject[node_id], _eject_cred[node_id], 1);
    }
  }

  // 4. Connect interposer mesh channels (ports 0..3).
  for (int index = 0; index < _interposer_routers; ++index) {
    const int x = _LocalX(index, _interposer_k);
    const int y = _LocalY(index, _interposer_k);
    const int id = InterposerRouter(index);
    const int base = _InterposerChannelBase(index);
    const int right = ((x + 1) % _interposer_k) + y * _interposer_k;
    const int left = ((x + _interposer_k - 1) % _interposer_k) + y * _interposer_k;
    const int up = x + ((y + 1) % _interposer_k) * _interposer_k;
    const int down = x + ((y + _interposer_k - 1) % _interposer_k) * _interposer_k;

    _SetLatency(_chan[base], _chan_cred[base], _interposer_latency);
    _SetLatency(_chan[base + 1], _chan_cred[base + 1], _interposer_latency);
    _SetLatency(_chan[base + 2], _chan_cred[base + 2], _interposer_latency);
    _SetLatency(_chan[base + 3], _chan_cred[base + 3], _interposer_latency);

    _routers[id]->AddInputChannel(_chan[_InterposerChannelBase(right) + 1],
                                  _chan_cred[_InterposerChannelBase(right) + 1]);
    _routers[id]->AddInputChannel(_chan[_InterposerChannelBase(left) + 0],
                                  _chan_cred[_InterposerChannelBase(left) + 0]);
    _routers[id]->AddInputChannel(_chan[_InterposerChannelBase(up) + 3],
                                  _chan_cred[_InterposerChannelBase(up) + 3]);
    _routers[id]->AddInputChannel(_chan[_InterposerChannelBase(down) + 2],
                                  _chan_cred[_InterposerChannelBase(down) + 2]);

    _routers[id]->AddOutputChannel(_chan[base], _chan_cred[base]);
    _routers[id]->AddOutputChannel(_chan[base + 1], _chan_cred[base + 1]);
    _routers[id]->AddOutputChannel(_chan[base + 2], _chan_cred[base + 2]);
    _routers[id]->AddOutputChannel(_chan[base + 3], _chan_cred[base + 3]);
  }

  // 5. Connect vertical links (VL): port 5 on chiplet boundary router, port 4 on interposer router.
  int channel = _chiplets * 4 * _routers_per_chiplet + 4 * _interposer_routers;
  for (int chiplet = 0; chiplet < _chiplets; ++chiplet) {
    for (int boundary = 0; boundary < _boundary_routers; ++boundary) {
      const int local = _BoundaryLocalRouter(boundary, _chiplet_k,
                                             _boundary_routers);
      const int chiplet_router = ChipletRouter(chiplet, local);
      const int interposer_router = InterposerRouter(
          chiplet * _boundary_routers + boundary);

      _SetLatency(_chan[channel], _chan_cred[channel], 1);
      _routers[chiplet_router]->AddOutputChannel(_chan[channel],
                                                 _chan_cred[channel]);
      _routers[interposer_router]->AddInputChannel(_chan[channel],
                                                   _chan_cred[channel]);
      ++channel;

      _SetLatency(_chan[channel], _chan_cred[channel], 1);
      _routers[interposer_router]->AddOutputChannel(_chan[channel],
                                                   _chan_cred[channel]);
      _routers[chiplet_router]->AddInputChannel(_chan[channel],
                                                _chan_cred[channel]);
      ++channel;
    }
  }

  assert(channel == _channels);

  _BuildUpDownTables(_size, _chiplets, _chiplet_k, _boundary_routers, _interposer_k);
}

int ChipletMesh::ChipletOfNode(int node)
{
  return node / gChipletNodesPerChiplet;
}

int ChipletMesh::LocalNodeOf(int node)
{
  return node % gChipletNodesPerChiplet;
}

int ChipletMesh::ChipletRouter(int chiplet, int local_router)
{
  return chiplet * gChipletRoutersPerChiplet + local_router;
}

int ChipletMesh::InterposerRouter(int index)
{
  return gChipletNum * gChipletRoutersPerChiplet + index;
}

void ChipletMesh::RegisterRoutingFunctions()
{
  gRoutingFunctionMap["naive_xy_chiplet_mesh"] = &naive_xy_chiplet_mesh;
  gRoutingFunctionMap["mtr_chiplet_mesh"] = &mtr_chiplet_mesh;
  gRoutingFunctionMap["presort_mtr_chiplet_mesh"] = &presort_mtr_chiplet_mesh;
  gRoutingFunctionMap["depth_first_chiplet_mesh"] = &depth_first_chiplet_mesh;
  gRoutingFunctionMap["updown_chiplet_mesh"] = &updown_chiplet_mesh;
  gRoutingFunctionMap["global_2vc_chiplet_mesh"] = &global_2vc_chiplet_mesh;
  gRoutingFunctionMap["deft_chiplet_mesh"] = &deft_chiplet_mesh;
  gRoutingFunctionMap["vda_chiplet_mesh"] = &vda_chiplet_mesh;
}

// ---------------------------------------------------------------------------
// 1. Naive XY (Deadlock-prone Baseline):
//    Locally deadlock-free XY inside chiplets + XY on interposer, nearest-VL
//    boundary selection with 1 VC and NO boundary turn restrictions.
//    Forms cross-chiplet cyclic channel dependencies and deadlocks.
// ---------------------------------------------------------------------------
void naive_xy_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                           OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(inject || ((f->vc >= vc_begin) && (f->vc <= vc_end)));

  if (inject) {
    _AddRoute(outputs, -1, vc_begin, vc_end);
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                vc_begin, vc_end);
      return;
    }

    // Physically exit at the boundary corner facing the destination chiplet
    // (unrestricted local XY + interposer XY -> creates cross-chiplet CDG cycles).
    const int out_b = destination_chiplet % gBoundaryRouters;
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK),
                vc_begin, vc_end);
    } else {
      _AddRoute(outputs, 5, vc_begin, vc_end);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int source_chiplet = ChipletMesh::ChipletOfNode(f->src);
  const int in_b = source_chiplet % gBoundaryRouters;
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    _AddRoute(outputs, 4, vc_begin, vc_end);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer,
                             gInterposerK),
              vc_begin, vc_end);
  }
}

// ---------------------------------------------------------------------------
// 2. Faithful MTR (Yin et al., ISCA 2018):
//    Uses the exact offline SetTurns solution (scripts/mtr_turn_restrictions.py)
//    for 4x4 chiplet corner boundaries [0, 3, 12, 15] with 8 unilateral boundary
//    turn restrictions:
//      InR  = [0.25, 0.8125, 0.8125, 0.25], OutR = [0.8125, 0.25, 0.25, 0.8125]
//    All 16 local nodes are 100% reachable via Ci closest-legal boundary tables,
//    provably acyclic with 1 VC everywhere even with intra-chiplet XY traffic.
// ---------------------------------------------------------------------------
void mtr_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                      OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(inject || ((f->vc >= vc_begin) && (f->vc <= vc_end)));

  if (inject) {
    _AddRoute(outputs, -1, vc_begin, vc_end);
    return;
  }

  // Offline SetTurns Ci tables for k=4, corners [0, 3, 12, 15]
  static const int kInBoundary4[16] = {
      0, 1, 1, 1,
      0, 1, 1, 3,
      0, 2, 1, 3,
      2, 2, 2, 3
  };
  static const int kOutBoundary4[16] = {
      0, 1, 1, 1,
      0, 0, 0, 3,
      0, 0, 3, 3,
      2, 2, 2, 3
  };

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                vc_begin, vc_end);
      return;
    }

    const int src_local = ChipletMesh::LocalNodeOf(f->src);
    const int out_b = (gChipletK == 4 && gBoundaryRouters == 4 && gBoundaryPlacementMode == 0)
                          ? kOutBoundary4[src_local]
                          : 0;
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK),
                vc_begin, vc_end);
    } else {
      _AddRoute(outputs, 5, vc_begin, vc_end);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int in_b = (gChipletK == 4 && gBoundaryRouters == 4 && gBoundaryPlacementMode == 0)
                       ? kInBoundary4[destination_local]
                       : 0;
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    _AddRoute(outputs, 4, vc_begin, vc_end);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer,
                             gInterposerK),
              vc_begin, vc_end);
  }
}

// ---------------------------------------------------------------------------
// 3. Presort-TRA / Load-Balanced MTR (requires boundary_placement = top_edge):
//    Places one boundary router per column along y=0 and prohibits all +/-X
//    inbound/outbound boundary turns. Outbound traffic uses purely -Y links;
//    inbound traffic uses purely +Y links. Since intra-chiplet XY never turns
//    Y->X or reverses +Y->-Y, the global CDG is strictly acyclic with 1 VC
//    while utilizing 100% of all boundary links evenly.
// ---------------------------------------------------------------------------
void presort_mtr_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                              OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(inject || ((f->vc >= vc_begin) && (f->vc <= vc_end)));

  if (inject) {
    _AddRoute(outputs, -1, vc_begin, vc_end);
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                vc_begin, vc_end);
      return;
    }

    // Exit vertically (-Y only) via the boundary in the source's own column.
    const int col = _LocalX(local, gChipletK);
    const int out_b = col % gBoundaryRouters;
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK),
                vc_begin, vc_end);
    } else {
      _AddRoute(outputs, 5, vc_begin, vc_end);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int dst_col = _LocalX(destination_local, gChipletK);
  const int in_b = dst_col % gBoundaryRouters;
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    _AddRoute(outputs, 4, vc_begin, vc_end);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer,
                             gInterposerK),
              vc_begin, vc_end);
  }
}

// ---------------------------------------------------------------------------
// 4. Depth-First (2025) — Chiplet-Only VC Separation, VC-Free Interposer:
//    Uses unrestricted nearest-VL corner routing (shortest paths, zero turn
//    restrictions). Applies 2 VCs ONLY inside chiplets (VC0 for outbound &
//    local traffic, VC1 for inbound traffic from interposer), while keeping
//    all interposer links strictly on VC0 (1 VC). Global CDG is a 3-layer DAG:
//    Chiplet(VC0) -> Interposer(VC0) -> Chiplet(VC1).
// ---------------------------------------------------------------------------
void depth_first_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                              OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(vc_end - vc_begin + 1 >= 2);

  const int vc_out = vc_begin;
  const int vc_in = vc_begin + 1;

  if (inject) {
    const int src_c = ChipletMesh::ChipletOfNode(f->src);
    const int dst_c = ChipletMesh::ChipletOfNode(f->dest);
    if (src_c == dst_c) {
      // Table I & Algorithm 3: Local Adaptivity Enabled -> intra-chiplet can use both Z- and Z+
      f->ph = 2;
      _AddRoute(outputs, -1, vc_out, vc_in);
    } else {
      f->ph = 0; // phase 0: descending / source chiplet & interposer (Z-)
      _AddRoute(outputs, -1, vc_out, vc_out);
    }
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      if (f->ph == 2) {
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                  vc_out, vc_in);
      } else {
        const int target_vc = (f->ph == 1) ? vc_in : vc_out;
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                  target_vc, target_vc);
      }
      return;
    }

    const int src_local = ChipletMesh::LocalNodeOf(f->src);
    const int out_b = _NearestBoundaryIndex(src_local);
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK),
                vc_out, vc_out);
    } else {
      _AddRoute(outputs, 5, vc_out, vc_out);
    }
    return;
  }

  // Interposer router: strictly uses vc_out (1 VC on interposer links),
  // and promotes to vc_in only when entering the destination chiplet via VL.
  const int current_interposer = router_id - interposer_base;
  const int in_b = _NearestBoundaryIndex(destination_local);
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    f->ph = 1;
    _AddRoute(outputs, 4, vc_in, vc_in);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer,
                             gInterposerK),
              vc_out, vc_out);
  }
}

// ---------------------------------------------------------------------------
// 5. Flat Up*/Down* (MTR ISCA 2018 Baseline):
//    Treats the entire chiplet + interposer network as a flat irregular graph,
//    builds a BFS spanning tree rooted at the interposer center, and forbids
//    DOWN->UP turns (1 VC everywhere, provably deadlock-free, non-modular).
// ---------------------------------------------------------------------------
void updown_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                         OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(inject || ((f->vc >= vc_begin) && (f->vc <= vc_end)));

  if (inject) {
    f->ph = 0; // 0 = UP phase, 1 = DOWN phase
    _AddRoute(outputs, -1, vc_begin, vc_end);
    return;
  }

  const int router_id = r->GetID();
  const int dst_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int dst_local = ChipletMesh::LocalNodeOf(f->dest);
  const int dst_router = ChipletMesh::ChipletRouter(dst_chiplet, dst_local);

  if (router_id == dst_router) {
    _AddRoute(outputs, 4, vc_begin, vc_end);
    return;
  }

  const int ph = (f->ph == 1) ? 1 : 0;
  const int out_port = gUpDownNextPort[ph][router_id][dst_router];
  assert(out_port >= 0);
  f->ph = gUpDownNextPhase[ph][router_id][dst_router];
  _AddRoute(outputs, out_port, vc_begin, vc_end);
}

// ---------------------------------------------------------------------------
// 6. Global 2-VC / VC-based Baseline (MTR ISCA 2018 Baseline):
//    Unrestricted nearest-VL corner routing using 2 VCs across both chiplets
//    and interposer: VC0 for source chiplet, VC1 for interposer + dest chiplet
//    (or VC0..VC1 free on interposer with VC1 strictly for dest chiplet).
// ---------------------------------------------------------------------------
void global_2vc_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                             OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(vc_end - vc_begin + 1 >= 2);

  const int vc0 = vc_begin;
  const int vc1 = vc_begin + 1;

  if (inject) {
    f->ph = 0;
    _AddRoute(outputs, -1, vc0, vc0);
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      const int target_vc = (f->ph == 1) ? vc1 : vc0;
      _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                target_vc, target_vc);
      return;
    }

    const int src_local = ChipletMesh::LocalNodeOf(f->src);
    const int out_b = _NearestBoundaryIndex(src_local);
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK), vc0, vc0);
    } else {
      // Allow both VCs on interposer links (full 2-VC interposer vs Depth-First's 1-VC interposer)
      _AddRoute(outputs, 5, vc0, vc1);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int in_b = _NearestBoundaryIndex(destination_local);
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    f->ph = 1;
    _AddRoute(outputs, 4, vc1, vc1);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer,
                             gInterposerK),
              vc0, vc1);
  }
}

// ---------------------------------------------------------------------------
// 7. DeFT (Taheri et al., DATE 2022) — 2.5D Baseline for Depth-First Fig. 11:
//    2 VCs across both chiplets and interposer; partially-adaptive in X-Y/Z
//    (intra-chiplet & interposer may use both VCs; destination chiplet enters
//    on VC1 to break cross-layer cycles).
// ---------------------------------------------------------------------------
void deft_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                       OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(vc_end - vc_begin + 1 >= 2);

  const int vc0 = vc_begin;
  const int vc1 = vc_begin + 1;

  if (inject) {
    const int src_c = ChipletMesh::ChipletOfNode(f->src);
    const int dst_c = ChipletMesh::ChipletOfNode(f->dest);
    f->ph = (src_c == dst_c) ? 2 : 0;
    _AddRoute(outputs, -1, vc0, (src_c == dst_c) ? vc1 : vc0);
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      if (f->ph == 2) {
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK), vc0, vc1);
      } else {
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK), vc1, vc1);
      }
      return;
    }

    const int src_local = ChipletMesh::LocalNodeOf(f->src);
    const int out_b = _NearestBoundaryIndex(src_local);
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK), vc0, vc0);
    } else {
      _AddRoute(outputs, 5, vc0, vc1);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int in_b = _NearestBoundaryIndex(destination_local);
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    f->ph = 1;
    _AddRoute(outputs, 4, vc1, vc1);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer, gInterposerK),
              vc0, vc1);
  }
}

// ---------------------------------------------------------------------------
// 8. VDA (Yu et al., GLSVLSI 2024) — 2.5D Baseline for Depth-First Fig. 11:
//    Duato-based 2-VC scheme across both chiplets and interposer:
//    VC0 = adaptive VC (usable everywhere in X-Y/Z), VC1 = escape VC
//    (strictly acyclic: only entered on interposer->dest chiplet or intra).
// ---------------------------------------------------------------------------
void vda_chiplet_mesh(const Router *r, const Flit *f, int in_channel,
                      OutputSet *outputs, bool inject)
{
  (void)in_channel;

  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(vc_end - vc_begin + 1 >= 2);

  const int vc_adapt = vc_begin;
  const int vc_escape = vc_begin + 1;

  if (inject) {
    const int src_c = ChipletMesh::ChipletOfNode(f->src);
    const int dst_c = ChipletMesh::ChipletOfNode(f->dest);
    f->ph = (src_c == dst_c) ? 2 : 0;
    _AddRoute(outputs, -1, vc_adapt, vc_escape);
    return;
  }

  const int interposer_base = gChipletNum * gChipletRoutersPerChiplet;
  const int router_id = r->GetID();
  const int destination_chiplet = ChipletMesh::ChipletOfNode(f->dest);
  const int destination_local = ChipletMesh::LocalNodeOf(f->dest);

  if (router_id < interposer_base) {
    const int chiplet = router_id / gChipletRoutersPerChiplet;
    const int local = router_id % gChipletRoutersPerChiplet;

    if (chiplet == destination_chiplet) {
      // Destination chiplet: escape VC1 is always deadlock-free; adaptive VC0
      // is also permitted when local occupancy is lower (Duato's theorem).
      if (f->ph == 2) {
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                  vc_adapt, vc_escape);
      } else {
        _AddRoute(outputs, _LocalMeshNext(local, destination_local, gChipletK),
                  vc_escape, vc_escape);
      }
      return;
    }

    const int src_local = ChipletMesh::LocalNodeOf(f->src);
    const int out_b = _NearestBoundaryIndex(src_local);
    const int boundary = _BoundaryLocalRouter(out_b, gChipletK, gBoundaryRouters);
    if (local != boundary) {
      _AddRoute(outputs, _LocalMeshNext(local, boundary, gChipletK),
                vc_adapt, vc_adapt);
    } else {
      _AddRoute(outputs, 5, vc_adapt, vc_escape);
    }
    return;
  }

  const int current_interposer = router_id - interposer_base;
  const int in_b = _NearestBoundaryIndex(destination_local);
  const int target_interposer = destination_chiplet * gBoundaryRouters + in_b;
  if (current_interposer == target_interposer) {
    f->ph = 1;
    _AddRoute(outputs, 4, vc_escape, vc_escape);
  } else {
    _AddRoute(outputs,
              _LocalMeshNext(current_interposer, target_interposer, gInterposerK),
              vc_adapt, vc_escape);
  }
}

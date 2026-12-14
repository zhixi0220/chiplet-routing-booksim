#include "booksim.hpp"
#include "chiplet_35d.hpp"
#include "traffic.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <limits>
#include <sstream>
#include <utility>
#include <vector>

using namespace std;

namespace {

struct _ChipletInfo {
  int id;
  int tier;        // 0 = base interposer, 1 = IOD, 2 = compute chiplet
  int parent;      // -1 for base interposer
  int nx, ny;
  int min_id, max_id;
  int min_hid, max_hid;
};

struct _ICRTEntry {
  int min_hid;
  int max_hid;
  int vl_router;   // global router ID on the current chiplet hosting the Up VL
};

struct _RouterMeta {
  int chiplet_id;
  int tier;
  int lx, ly;
  int nx, ny;
  int chiplet_min_id;
  int chiplet_max_id;
  int up_port;         // -1 if none
  int down_port;       // -1 if none
  int down_vl_router;  // global router ID on current chiplet for Down VL (-1 on base)
  vector<_ICRTEntry> icrt;
};

struct _VLink {
  int lower_r;
  int upper_r;
};

vector<_ChipletInfo> g35DChiplets;
vector<_RouterMeta> g35DRouters;
vector<_VLink> g35DVLinks;

void _SetLatency(FlitChannel *channel, CreditChannel *credit, int latency)
{
  channel->SetLatency(latency);
  credit->SetLatency(latency);
}

int _LocalXYPort(int lx, int ly, int tx, int ty)
{
  if (lx == tx && ly == ty) {
    return 4; // Local
  }
  if (lx != tx) {
    return (lx < tx) ? 0 : 1; // 0=+X, 1=-X
  }
  return (ly < ty) ? 2 : 3;   // 2=+Y, 3=-Y
}

// Select which subset of candidate VLs remain active after removing `remove_pct`%.
vector<int> _ActiveVLIndices(int total_vls, int remove_pct, bool asymmetric_for_opt)
{
  int keep = max(1, total_vls * (100 - remove_pct) / 100);
  if (keep >= total_vls) {
    vector<int> all(total_vls);
    for (int i = 0; i < total_vls; ++i) all[i] = i;
    return all;
  }

  vector<int> active;
  if (asymmetric_for_opt) {
    // Non-uniform VL placement (e.g. clustered toward one edge) to expose
    // Nearest-VL imbalance vs MILP-Optimized VL balancing (Fig. 15).
    for (int i = 0; i < keep; ++i) {
      active.push_back(i);
    }
    return active;
  }

  // Evenly spaced selection across available positions
  for (int i = 0; i < keep; ++i) {
    int idx = (keep == 1) ? 0 : (i * (total_vls - 1)) / (keep - 1);
    active.push_back(idx);
  }
  return active;
}

// Compute static router -> VL assignment for a chiplet given candidate VL router IDs.
// - "nearest": minimizes Manhattan distance per router (ties broken by lowest VL id).
// - "optimized": minimizes Fig. 8 MILP objective sum_v (rho * D_v + L_v), balancing
//   router load evenly across all VLs while minimizing total Manhattan distance.
vector<int> _AssignVLs(const vector<int> &routers, const vector<int> &vls,
                       const string &policy)
{
  const int R = (int)routers.size();
  const int V = (int)vls.size();
  assert(V > 0);
  vector<int> assign(R, vls[0]);

  auto dist_rv = [&](int r_id, int v_id) {
    return abs(g35DRouters[r_id].lx - g35DRouters[v_id].lx) +
           abs(g35DRouters[r_id].ly - g35DRouters[v_id].ly);
  };

  if (policy != "optimized" || V == 1) {
    for (int i = 0; i < R; ++i) {
      int best_v = vls[0];
      int best_d = numeric_limits<int>::max();
      for (int j = 0; j < V; ++j) {
        int d = dist_rv(routers[i], vls[j]);
        if (d < best_d) {
          best_d = d;
          best_v = vls[j];
        }
      }
      assign[i] = best_v;
    }
    return assign;
  }

  // Optimized (Fig. 8 MILP objective: load balance + minimum distance):
  // Initialize with nearest, then iteratively rebalance overloaded VLs to
  // underloaded VLs with minimum distance penalty (exact swap / move local search).
  vector<int> choice(R, 0);
  vector<int> load(V, 0);
  for (int i = 0; i < R; ++i) {
    int best_j = 0;
    int best_d = numeric_limits<int>::max();
    for (int j = 0; j < V; ++j) {
      int d = dist_rv(routers[i], vls[j]);
      if (d < best_d) {
        best_d = d;
        best_j = j;
      }
    }
    choice[i] = best_j;
    load[best_j]++;
  }

  const int target_max = (R + V - 1) / V;
  const int target_min = R / V;

  // Move routers from overloaded VLs (load > target_max) to underloaded VLs
  // choosing the move with minimal Manhattan distance increase.
  bool improved = true;
  while (improved) {
    improved = false;
    int best_i = -1;
    int best_to = -1;
    int best_delta = numeric_limits<int>::max();

    for (int i = 0; i < R; ++i) {
      int cur = choice[i];
      if (load[cur] <= target_max) continue;
      int cur_d = dist_rv(routers[i], vls[cur]);
      for (int j = 0; j < V; ++j) {
        if (load[j] >= target_max) continue;
        int delta = dist_rv(routers[i], vls[j]) - cur_d;
        if (delta < best_delta) {
          best_delta = delta;
          best_i = i;
          best_to = j;
        }
      }
    }
    if (best_i >= 0) {
      load[choice[best_i]]--;
      choice[best_i] = best_to;
      load[best_to]++;
      improved = true;
    }
  }

  // Also lift any underloaded VL (< target_min) from VLs at target_max
  improved = true;
  while (improved) {
    improved = false;
    int best_i = -1;
    int best_to = -1;
    int best_delta = numeric_limits<int>::max();
    for (int i = 0; i < R; ++i) {
      int cur = choice[i];
      if (load[cur] <= target_min) continue;
      int cur_d = dist_rv(routers[i], vls[cur]);
      for (int j = 0; j < V; ++j) {
        if (load[j] >= target_min) continue;
        int delta = dist_rv(routers[i], vls[j]) - cur_d;
        if (delta < best_delta) {
          best_delta = delta;
          best_i = i;
          best_to = j;
        }
      }
    }
    if (best_i >= 0) {
      load[choice[best_i]]--;
      choice[best_i] = best_to;
      load[best_to]++;
      improved = true;
    }
  }

  // Pairwise swap to minimize total Manhattan distance at fixed balanced load
  improved = true;
  while (improved) {
    improved = false;
    for (int i = 0; i < R; ++i) {
      for (int j = i + 1; j < R; ++j) {
        if (choice[i] == choice[j]) continue;
        int before = dist_rv(routers[i], vls[choice[i]]) + dist_rv(routers[j], vls[choice[j]]);
        int after  = dist_rv(routers[i], vls[choice[j]]) + dist_rv(routers[j], vls[choice[i]]);
        if (after < before) {
          swap(choice[i], choice[j]);
          improved = true;
        }
      }
    }
  }

  for (int i = 0; i < R; ++i) {
    assign[i] = vls[choice[i]];
  }
  return assign;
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

void _AddRoute(OutputSet *outputs, int port, int begin, int end)
{
  outputs->Clear();
  outputs->AddRange(port, begin, end);
}

} // namespace

Chiplet35D::Chiplet35D(const Configuration &config, const string &name)
  : Network(config, name),
    _num_iods(3),
    _iod_vl_remove_pct(0),
    _chiplet_vl_remove_pct(0),
    _interposer_latency(1),
    _vl_selection("nearest")
{
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
}

Chiplet35D::~Chiplet35D()
{
}

void Chiplet35D::_ComputeSize(const Configuration &config)
{
  _num_iods = config.GetInt("num_iods");
  _iod_vl_remove_pct = config.GetInt("iod_vl_remove_pct");
  _chiplet_vl_remove_pct = config.GetInt("chiplet_vl_remove_pct");
  _interposer_latency = config.GetInt("interposer_latency");
  _vl_selection = config.GetStr("vl_selection");

  assert(_num_iods >= 1);
  assert(_iod_vl_remove_pct >= 0 && _iod_vl_remove_pct < 100);
  assert(_chiplet_vl_remove_pct >= 0 && _chiplet_vl_remove_pct < 100);

  g35DChiplets.clear();
  g35DRouters.clear();
  g35DVLinks.clear();
  gTrafficChipletRanges.clear();

  // Build 3-tier tree with Depth-First Pre-Order IDs (Fig. 6):
  //   Tier 0: Base Interposer (2*num_iods x 4)
  //   Tier 1: num_iods IODs (each 2 x 4)
  //   Tier 2: 2 Compute Chiplets per IOD (each 2 x 2)
  const int base_nx = 2 * _num_iods;
  const int base_ny = 4;
  const int base_nodes = base_nx * base_ny;
  const int total_nodes = base_nodes + _num_iods * (8 + 4 + 4);

  g35DRouters.resize(total_nodes);

  // Chiplet 0: Base Interposer
  _ChipletInfo base_c;
  base_c.id = 0;
  base_c.tier = 0;
  base_c.parent = -1;
  base_c.nx = base_nx;
  base_c.ny = base_ny;
  base_c.min_id = 0;
  base_c.max_id = base_nodes - 1;
  base_c.min_hid = 0;
  base_c.max_hid = total_nodes - 1;
  g35DChiplets.push_back(base_c);
  gTrafficChipletRanges.push_back(make_pair(base_c.min_id, base_c.max_id));

  for (int y = 0; y < base_ny; ++y) {
    for (int x = 0; x < base_nx; ++x) {
      int r = y * base_nx + x;
      g35DRouters[r].chiplet_id = 0;
      g35DRouters[r].tier = 0;
      g35DRouters[r].lx = x;
      g35DRouters[r].ly = y;
      g35DRouters[r].nx = base_nx;
      g35DRouters[r].ny = base_ny;
      g35DRouters[r].chiplet_min_id = base_c.min_id;
      g35DRouters[r].chiplet_max_id = base_c.max_id;
      g35DRouters[r].up_port = -1;
      g35DRouters[r].down_port = -1;
      g35DRouters[r].down_vl_router = -1;
    }
  }

  int next_id = base_nodes;
  for (int i = 0; i < _num_iods; ++i) {
    // Tier 1: IOD i (2 x 4)
    int iod_cid = (int)g35DChiplets.size();
    _ChipletInfo iod;
    iod.id = iod_cid;
    iod.tier = 1;
    iod.parent = 0;
    iod.nx = 2;
    iod.ny = 4;
    iod.min_id = next_id;
    iod.max_id = next_id + 7;
    iod.min_hid = next_id;
    iod.max_hid = next_id + 15; // includes IOD + 2 compute chiplets
    g35DChiplets.push_back(iod);
    gTrafficChipletRanges.push_back(make_pair(iod.min_id, iod.max_id));

    for (int y = 0; y < 4; ++y) {
      for (int x = 0; x < 2; ++x) {
        int r = next_id + y * 2 + x;
        g35DRouters[r].chiplet_id = iod_cid;
        g35DRouters[r].tier = 1;
        g35DRouters[r].lx = x;
        g35DRouters[r].ly = y;
        g35DRouters[r].nx = 2;
        g35DRouters[r].ny = 4;
        g35DRouters[r].chiplet_min_id = iod.min_id;
        g35DRouters[r].chiplet_max_id = iod.max_id;
        g35DRouters[r].up_port = -1;
        g35DRouters[r].down_port = -1;
        g35DRouters[r].down_vl_router = -1;
      }
    }
    next_id += 8;

    // Tier 2: 2 Compute Chiplets per IOD (each 2 x 2)
    for (int sub = 0; sub < 2; ++sub) {
      int cc_cid = (int)g35DChiplets.size();
      _ChipletInfo cc;
      cc.id = cc_cid;
      cc.tier = 2;
      cc.parent = iod_cid;
      cc.nx = 2;
      cc.ny = 2;
      cc.min_id = next_id;
      cc.max_id = next_id + 3;
      cc.min_hid = next_id;
      cc.max_hid = next_id + 3;
      g35DChiplets.push_back(cc);
      gTrafficChipletRanges.push_back(make_pair(cc.min_id, cc.max_id));

      for (int y = 0; y < 2; ++y) {
        for (int x = 0; x < 2; ++x) {
          int r = next_id + y * 2 + x;
          g35DRouters[r].chiplet_id = cc_cid;
          g35DRouters[r].tier = 2;
          g35DRouters[r].lx = x;
          g35DRouters[r].ly = y;
          g35DRouters[r].nx = 2;
          g35DRouters[r].ny = 2;
          g35DRouters[r].chiplet_min_id = cc.min_id;
          g35DRouters[r].chiplet_max_id = cc.max_id;
          g35DRouters[r].up_port = -1;
          g35DRouters[r].down_port = -1;
          g35DRouters[r].down_vl_router = -1;
        }
      }
      next_id += 4;
    }
  }
  assert(next_id == total_nodes);

  // Determine active Vertical Links (VLs)
  const bool asym = (_vl_selection == "nearest_asym" || _vl_selection == "optimized_asym");
  const string policy = (_vl_selection == "optimized" || _vl_selection == "optimized_asym")
                            ? "optimized" : "nearest";

  vector<int> iod_vl_pos = _ActiveVLIndices(8, _iod_vl_remove_pct, asym);
  vector<int> cc_vl_pos = _ActiveVLIndices(4, _chiplet_vl_remove_pct, asym);

  // Base Interposer routers list
  vector<int> base_routers;
  for (int r = base_c.min_id; r <= base_c.max_id; ++r) base_routers.push_back(r);

  for (int i = 0; i < _num_iods; ++i) {
    const _ChipletInfo &iod = g35DChiplets[1 + i * 3];
    vector<int> iod_routers;
    for (int r = iod.min_id; r <= iod.max_id; ++r) iod_routers.push_back(r);

    // Interposer <-> IOD VLs
    vector<int> base_vls_for_iod;
    vector<int> iod_down_vls;
    for (size_t k = 0; k < iod_vl_pos.size(); ++k) {
      int pos = iod_vl_pos[k];
      int lx = pos % 2;
      int ly = pos / 2;
      int lower_r = ly * base_nx + (2 * i + lx);
      int upper_r = iod.min_id + pos;
      g35DVLinks.push_back({lower_r, upper_r});
      base_vls_for_iod.push_back(lower_r);
      iod_down_vls.push_back(upper_r);
    }

    // Populate Base Interposer ICRT entry for IOD i's hID range
    vector<int> base_assign = _AssignVLs(base_routers, base_vls_for_iod, policy);
    for (size_t idx = 0; idx < base_routers.size(); ++idx) {
      g35DRouters[base_routers[idx]].icrt.push_back({iod.min_hid, iod.max_hid, base_assign[idx]});
    }

    // Populate IOD i default downward VL
    vector<int> iod_down_assign = _AssignVLs(iod_routers, iod_down_vls, policy);
    for (size_t idx = 0; idx < iod_routers.size(); ++idx) {
      g35DRouters[iod_routers[idx]].down_vl_router = iod_down_assign[idx];
    }

    // IOD <-> Compute Chiplet VLs
    for (int sub = 0; sub < 2; ++sub) {
      const _ChipletInfo &cc = g35DChiplets[1 + i * 3 + 1 + sub];
      vector<int> cc_routers;
      for (int r = cc.min_id; r <= cc.max_id; ++r) cc_routers.push_back(r);

      vector<int> iod_vls_for_cc;
      vector<int> cc_down_vls;
      for (size_t k = 0; k < cc_vl_pos.size(); ++k) {
        int pos = cc_vl_pos[k];
        int lx = pos % 2;
        int ly = pos / 2;
        int lower_r = iod.min_id + (sub * 2 + ly) * 2 + lx;
        int upper_r = cc.min_id + pos;
        g35DVLinks.push_back({lower_r, upper_r});
        iod_vls_for_cc.push_back(lower_r);
        cc_down_vls.push_back(upper_r);
      }

      // Populate IOD i ICRT entry for Compute Chiplet sub
      vector<int> iod_up_assign = _AssignVLs(iod_routers, iod_vls_for_cc, policy);
      for (size_t idx = 0; idx < iod_routers.size(); ++idx) {
        g35DRouters[iod_routers[idx]].icrt.push_back({cc.min_hid, cc.max_hid, iod_up_assign[idx]});
      }

      // Populate Compute Chiplet default downward VL
      vector<int> cc_down_assign = _AssignVLs(cc_routers, cc_down_vls, policy);
      for (size_t idx = 0; idx < cc_routers.size(); ++idx) {
        g35DRouters[cc_routers[idx]].down_vl_router = cc_down_assign[idx];
      }
    }
  }

  _size = total_nodes;
  _nodes = total_nodes;
  // 4 intra-chiplet mesh channels per router + 2 unidirectional channels per VL
  _channels = 4 * total_nodes + 2 * (int)g35DVLinks.size();
}

void Chiplet35D::_BuildNet(const Configuration &config)
{
  // Count how many vertical ports each router has
  vector<bool> has_up(_size, false);
  vector<bool> has_down(_size, false);
  for (size_t i = 0; i < g35DVLinks.size(); ++i) {
    has_up[g35DVLinks[i].lower_r] = true;
    has_down[g35DVLinks[i].upper_r] = true;
  }

  // 1. Instantiate all routers:
  //    Ports: 0=+X, 1=-X, 2=+Y, 3=-Y, 4=Local, [optional Up], [optional Down]
  for (int r = 0; r < _size; ++r) {
    int ports = 5;
    if (has_up[r]) {
      g35DRouters[r].up_port = ports++;
    }
    if (has_down[r]) {
      g35DRouters[r].down_port = ports++;
    }
    ostringstream name;
    name << "c" << g35DRouters[r].chiplet_id << "_r" << r;
    _routers[r] = Router::NewRouter(config, this, name.str(), r, ports, ports);
    _timed_modules.push_back(_routers[r]);
  }

  // 2. Connect intra-chiplet 2D mesh channels (ports 0..3) and Local inject/eject (port 4)
  for (size_t c = 0; c < g35DChiplets.size(); ++c) {
    const _ChipletInfo &ci = g35DChiplets[c];
    const int lat = (ci.tier == 0) ? _interposer_latency : 1;
    for (int y = 0; y < ci.ny; ++y) {
      for (int x = 0; x < ci.nx; ++x) {
        int r = ci.min_id + y * ci.nx + x;
        int base = 4 * r;

        int right = ci.min_id + y * ci.nx + ((x + 1) % ci.nx);
        int left  = ci.min_id + y * ci.nx + ((x + ci.nx - 1) % ci.nx);
        int south = ci.min_id + ((y + 1) % ci.ny) * ci.nx + x;
        int north = ci.min_id + ((y + ci.ny - 1) % ci.ny) * ci.nx + x;

        for (int d = 0; d < 4; ++d) {
          _SetLatency(_chan[base + d], _chan_cred[base + d], lat);
        }

        _routers[r]->AddInputChannel(_chan[4 * right + 1], _chan_cred[4 * right + 1]);
        _routers[r]->AddInputChannel(_chan[4 * left  + 0], _chan_cred[4 * left  + 0]);
        _routers[r]->AddInputChannel(_chan[4 * south + 3], _chan_cred[4 * south + 3]);
        _routers[r]->AddInputChannel(_chan[4 * north + 2], _chan_cred[4 * north + 2]);

        _routers[r]->AddOutputChannel(_chan[base + 0], _chan_cred[base + 0]);
        _routers[r]->AddOutputChannel(_chan[base + 1], _chan_cred[base + 1]);
        _routers[r]->AddOutputChannel(_chan[base + 2], _chan_cred[base + 2]);
        _routers[r]->AddOutputChannel(_chan[base + 3], _chan_cred[base + 3]);

        // Port 4: Local inject/eject
        _routers[r]->AddInputChannel(_inject[r], _inject_cred[r]);
        _routers[r]->AddOutputChannel(_eject[r], _eject_cred[r]);
        _SetLatency(_inject[r], _inject_cred[r], 1);
        _SetLatency(_eject[r], _eject_cred[r], 1);
      }
    }
  }

  // 3. Connect Vertical Links (VLs) strictly in Up-then-Down order matching port indices!
  int ch = 4 * _size;
  // First pass: attach Up output on lower_r, and remember channel IDs for Down input on upper_r
  vector<int> up_chan_of_vl(g35DVLinks.size(), -1);
  vector<int> down_chan_of_vl(g35DVLinks.size(), -1);
  for (size_t i = 0; i < g35DVLinks.size(); ++i) {
    up_chan_of_vl[i] = ch++;
    down_chan_of_vl[i] = ch++;
    _SetLatency(_chan[up_chan_of_vl[i]], _chan_cred[up_chan_of_vl[i]], 1);
    _SetLatency(_chan[down_chan_of_vl[i]], _chan_cred[down_chan_of_vl[i]], 1);
  }
  assert(ch == _channels);

  // Map each router to its Up VL index and Down VL index
  vector<int> up_vl_idx(_size, -1);
  vector<int> down_vl_idx(_size, -1);
  for (size_t i = 0; i < g35DVLinks.size(); ++i) {
    up_vl_idx[g35DVLinks[i].lower_r] = (int)i;
    down_vl_idx[g35DVLinks[i].upper_r] = (int)i;
  }

  // Add Up port first, then Down port, on every router so port numbers match
  // g35DRouters[r].up_port and g35DRouters[r].down_port identically!
  for (int r = 0; r < _size; ++r) {
    if (up_vl_idx[r] >= 0) {
      int vi = up_vl_idx[r];
      // Up port sends on up_chan (to upper_r), receives on down_chan (from upper_r)
      _routers[r]->AddOutputChannel(_chan[up_chan_of_vl[vi]], _chan_cred[up_chan_of_vl[vi]]);
      _routers[r]->AddInputChannel(_chan[down_chan_of_vl[vi]], _chan_cred[down_chan_of_vl[vi]]);
    }
    if (down_vl_idx[r] >= 0) {
      int vi = down_vl_idx[r];
      // Down port sends on down_chan (to lower_r), receives on up_chan (from lower_r)
      _routers[r]->AddOutputChannel(_chan[down_chan_of_vl[vi]], _chan_cred[down_chan_of_vl[vi]]);
      _routers[r]->AddInputChannel(_chan[up_chan_of_vl[vi]], _chan_cred[up_chan_of_vl[vi]]);
    }
  }
}

void Chiplet35D::RegisterRoutingFunctions()
{
  gRoutingFunctionMap["depth_first_chiplet_35d"] = &depth_first_chiplet_35d;
}

// ---------------------------------------------------------------------------
// Depth-First 3.5D Routing (Algorithms 1, 2, 3 — Million et al., JETCAS 2025):
//   - Algorithm 2 (GetVerticalDirection): range check on local IDs and ICRT hIDs
//   - Algorithm 1 (RouteDepthFirst): routes to selected VL using local XY,
//     takes Up/Down VL, repeats on next chiplet
//   - Algorithm 3 (assignVCOutDepthFirst):
//       * 2 VCs (Z- = vc_begin, Z+ = vc_begin+1) in upper chiplets
//       * 1 VC  (Z- = vc_begin) ONLY in the base interposer (tier 0)
//       * Local Adaptivity Enabled (Table I): intra-chiplet in upper chiplets
//         can use both Z- and Z+
//       * Transition Z- -> Z+ happens at the first Upward VL
// ---------------------------------------------------------------------------
void depth_first_chiplet_35d(const Router *r, const Flit *f, int in_channel,
                             OutputSet *outputs, bool inject)
{
  int vc_begin, vc_end;
  _VcRange(f, &vc_begin, &vc_end);
  assert(vc_end - vc_begin + 1 >= 2);

  const int vc_zminus = vc_begin;
  const int vc_zplus = vc_begin + 1;

  // Helper: Algorithm 2 GetVerticalDirection -> 0=Current, +1=Up, -1=Down
  auto get_vdir = [](int rid, int dest, int *target_vl) -> int {
    const _RouterMeta &rm = g35DRouters[rid];
    if (dest >= rm.chiplet_min_id && dest <= rm.chiplet_max_id) {
      *target_vl = dest;
      return 0; // Current
    }
    for (size_t i = 0; i < rm.icrt.size(); ++i) {
      if (dest >= rm.icrt[i].min_hid && dest <= rm.icrt[i].max_hid) {
        *target_vl = rm.icrt[i].vl_router;
        return 1; // Up
      }
    }
    *target_vl = rm.down_vl_router;
    return -1; // Down
  };

  if (inject) {
    f->intm = -1; // VL routing flag off
    const _RouterMeta &src_m = g35DRouters[f->src];
    int tvl = -1;
    int vdir = get_vdir(f->src, f->dest, &tvl);

    if (src_m.tier == 0) {
      // Base interposer only has Z- (1 VC)
      f->ph = 0; // 0 = Z-, 1 = Z+, 2 = local adaptive (both)
      _AddRoute(outputs, -1, vc_zminus, vc_zminus);
    } else if (vdir == 0) {
      // Intra-chiplet on upper chiplet: Local Adaptivity Enabled (Table I)
      f->ph = 2;
      _AddRoute(outputs, -1, vc_zminus, vc_zplus);
    } else if (vdir == 1) {
      f->ph = 1; // Upward -> Z+
      _AddRoute(outputs, -1, vc_zplus, vc_zplus);
    } else {
      f->ph = 0; // Downward -> Z-
      _AddRoute(outputs, -1, vc_zminus, vc_zminus);
    }
    return;
  }

  const int rid = r->GetID();
  const _RouterMeta &rm = g35DRouters[rid];
  int tvl = -1;
  int vdir = get_vdir(rid, f->dest, &tvl);

  // Case A: Destination is in the current chiplet
  if (vdir == 0) {
    const _RouterMeta &dm = g35DRouters[f->dest];
    int out_port = _LocalXYPort(rm.lx, rm.ly, dm.lx, dm.ly);
    if (rm.tier == 0) {
      _AddRoute(outputs, out_port, vc_zminus, vc_zminus);
    } else if (f->ph == 2) {
      _AddRoute(outputs, out_port, vc_zminus, vc_zplus);
    } else {
      int vc = (f->ph == 1) ? vc_zplus : vc_zminus;
      _AddRoute(outputs, out_port, vc, vc);
    }
    return;
  }

  // Case B: Packet must be routed to a VL (Algorithm 1)
  // First router in chiplet (arriving via Local, Up, or Down) locks VL ID in f->intm
  const bool arrived_vertical_or_local =
      (in_channel == 4 || in_channel == rm.up_port || in_channel == rm.down_port);
  if (f->intm < 0 && arrived_vertical_or_local) {
    f->intm = tvl;
  }
  const int vl_dest = (f->intm >= 0) ? f->intm : tvl;

  int out_port = -1;
  if (rid == vl_dest) {
    out_port = (vdir == 1) ? rm.up_port : rm.down_port;
    assert(out_port >= 0);
    f->intm = -1; // clear VL routing flag upon taking VL
  } else {
    const _RouterMeta &vm = g35DRouters[vl_dest];
    out_port = _LocalXYPort(rm.lx, rm.ly, vm.lx, vm.ly);
  }

  // Algorithm 3: VC selection & Z- -> Z+ transition on Upward VL
  if (rid == vl_dest && vdir == 1) {
    f->ph = 1; // Transition Z- -> Z+ on upward VL!
    _AddRoute(outputs, out_port, vc_zplus, vc_zplus);
  } else if (rm.tier == 0) {
    // Base interposer horizontal channels strictly use Z- (1 VC)
    _AddRoute(outputs, out_port, vc_zminus, vc_zminus);
  } else {
    int vc = (f->ph == 1) ? vc_zplus : vc_zminus;
    _AddRoute(outputs, out_port, vc, vc);
  }
}

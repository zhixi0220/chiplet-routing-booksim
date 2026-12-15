#include "chiplet_bridge.hpp"

#include <iostream>
#include <sstream>
#include <iomanip>
#include <algorithm>
#include <queue>
#include <cmath>
#include <cassert>
#include <climits>

#include "booksim.hpp"
#include "globals.hpp"
#include "router.hpp"
#include "iq_router.hpp"

ChipletBridgeNet *ChipletBridgeNet::_instance = NULL;

ChipletBridgeNet::ChipletBridgeNet(const Configuration &config, const string &name)
  : Network(config, name)
{
  _instance = this;
  _ComputeSize(config);
  _Alloc();
  _BuildNet(config);
}

ChipletBridgeNet::~ChipletBridgeNet()
{
  if(_instance == this) {
    _instance = NULL;
  }
}

void ChipletBridgeNet::RegisterRoutingFunctions()
{
  gRoutingFunctionMap["naive_xy_chiplet_bridge"] = &ChipletBridgeNet::RouteNaiveXY;
  gRoutingFunctionMap["mtr_chiplet_bridge"]      = &ChipletBridgeNet::RouteMTR;
  gRoutingFunctionMap["vcsep_chiplet_bridge"]    = &ChipletBridgeNet::RouteVCSep;
  gRoutingFunctionMap["deft_chiplet_bridge"]     = &ChipletBridgeNet::RouteDeFT;
  gRoutingFunctionMap["itb_chiplet_bridge"]      = &ChipletBridgeNet::RouteITB;
  gRoutingFunctionMap["rc_chiplet_bridge"]       = &ChipletBridgeNet::RouteRC;
  gRoutingFunctionMap["dfbm_chiplet_bridge"]     = &ChipletBridgeNet::RouteDFBM;
}

void ChipletBridgeNet::_SetupArchitecture(const string &arch)
{
  _chiplets.clear();
  if(arch == "apu_68") {
    // RC Fig. 7 baseline: 4x(4x4 GPU) + 1x(2x2 CPU) = 68 nodes, 4x4 interposer = 16 routers -> 84 routers
    _interposer_w = 4;
    _interposer_h = 4;
    int node_off = 0;
    int quad_ix[4] = {0, 2, 0, 2};
    int quad_iy[4] = {0, 0, 2, 2};
    int b_loc[4] = {1, 2, 13, 14}; // RC Fig. 3a edge boundaries: (1,0),(2,0),(1,3),(2,3) in 4x4
    for(int c = 0; c < 4; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 4; cd.h = 4; cd.base_node = node_off; cd.num_nodes = 16; cd.is_cpu = false;
      for(int k = 0; k < 4; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        int ix = quad_ix[c] + (k % 2);
        int iy = quad_iy[c] + (k / 2);
        cd.interp_targets.push_back(iy * _interposer_w + ix);
      }
      _chiplets.push_back(cd);
      node_off += 16;
    }
    // CPU 2x2 at center -> interposer (1,1),(2,1),(1,2),(2,2)
    ChipletDesc cpu;
    cpu.id = 4; cpu.w = 2; cpu.h = 2; cpu.base_node = node_off; cpu.num_nodes = 4; cpu.is_cpu = true;
    int cpu_ix[4] = {1, 2, 1, 2};
    int cpu_iy[4] = {1, 1, 2, 2};
    for(int k = 0; k < 4; ++k) {
      cpu.boundaries.push_back(node_off + k);
      cpu.interp_targets.push_back(cpu_iy[k] * _interposer_w + cpu_ix[k]);
    }
    _chiplets.push_back(cpu);
    node_off += 4;
    _nodes = node_off; // 68
  } else if(arch == "apu_132_8x4") {
    // RC Fig. 14a: 8x(4x4 GPU) + 1x(2x2 CPU) = 132 nodes, 8x4 interposer = 32 routers -> 164 routers
    _interposer_w = 8;
    _interposer_h = 4;
    int node_off = 0;
    int b_loc[4] = {1, 2, 13, 14}; // edge boundaries in 4x4
    for(int c = 0; c < 8; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 4; cd.h = 4; cd.base_node = node_off; cd.num_nodes = 16; cd.is_cpu = false;
      int qx = (c % 4) * 2;
      int qy = (c / 4) * 2;
      for(int k = 0; k < 4; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        int ix = qx + (k % 2);
        int iy = qy + (k / 2);
        cd.interp_targets.push_back(iy * _interposer_w + ix);
      }
      _chiplets.push_back(cd);
      node_off += 16;
    }
    ChipletDesc cpu;
    cpu.id = 8; cpu.w = 2; cpu.h = 2; cpu.base_node = node_off; cpu.num_nodes = 4; cpu.is_cpu = true;
    int cpu_ix[4] = {3, 4, 3, 4};
    int cpu_iy[4] = {1, 1, 2, 2};
    for(int k = 0; k < 4; ++k) {
      cpu.boundaries.push_back(node_off + k);
      cpu.interp_targets.push_back(cpu_iy[k] * _interposer_w + cpu_ix[k]);
    }
    _chiplets.push_back(cpu);
    node_off += 4;
    _nodes = node_off; // 132
  } else if(arch == "apu_132_2x8") {
    // RC Fig. 14b: 2x(8x8 GPU) + 1x(2x2 CPU) = 132 nodes, 4x4 interposer = 16 routers -> 148 routers
    _interposer_w = 4;
    _interposer_h = 4;
    int node_off = 0;
    int b_loc[4] = {2, 5, 58, 61}; // RC Fig. 5 edge boundaries: (2,0),(5,0),(2,7),(5,7) in 8x8
    int g_ix[2][4] = {{0, 1, 0, 1}, {2, 3, 2, 3}};
    int g_iy[4] = {1, 1, 2, 2};
    for(int c = 0; c < 2; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 8; cd.h = 8; cd.base_node = node_off; cd.num_nodes = 64; cd.is_cpu = false;
      for(int k = 0; k < 4; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        cd.interp_targets.push_back(g_iy[k] * _interposer_w + g_ix[c][k]);
      }
      _chiplets.push_back(cd);
      node_off += 64;
    }
    ChipletDesc cpu;
    cpu.id = 2; cpu.w = 2; cpu.h = 2; cpu.base_node = node_off; cpu.num_nodes = 4; cpu.is_cpu = true;
    int cpu_ix[4] = {1, 2, 1, 2};
    int cpu_iy[4] = {1, 1, 2, 2};
    for(int k = 0; k < 4; ++k) {
      cpu.boundaries.push_back(node_off + k);
      cpu.interp_targets.push_back(cpu_iy[k] * _interposer_w + cpu_ix[k]);
    }
    _chiplets.push_back(cpu);
    node_off += 4;
    _nodes = node_off; // 132
  } else if(arch == "apu_272_4b") {
    // RC Fig. 14c: 4x(8x8 GPU, 4B) + 1x(4x4 CPU, 4B) = 272 nodes, 4x4 interposer = 16 routers -> 288 routers
    _interposer_w = 4;
    _interposer_h = 4;
    int node_off = 0;
    int quad_ix[4] = {0, 2, 0, 2};
    int quad_iy[4] = {0, 0, 2, 2};
    int b_loc[4] = {2, 5, 58, 61}; // RC Fig. 5 edge boundaries in 8x8
    for(int c = 0; c < 4; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 8; cd.h = 8; cd.base_node = node_off; cd.num_nodes = 64; cd.is_cpu = false;
      for(int k = 0; k < 4; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        int ix = quad_ix[c] + (k % 2);
        int iy = quad_iy[c] + (k / 2);
        cd.interp_targets.push_back(iy * _interposer_w + ix);
      }
      _chiplets.push_back(cd);
      node_off += 64;
    }
    ChipletDesc cpu;
    cpu.id = 4; cpu.w = 4; cpu.h = 4; cpu.base_node = node_off; cpu.num_nodes = 16; cpu.is_cpu = true;
    int cb_loc[4] = {5, 6, 9, 10};
    int cpu_ix[4] = {1, 2, 1, 2};
    int cpu_iy[4] = {1, 1, 2, 2};
    for(int k = 0; k < 4; ++k) {
      cpu.boundaries.push_back(node_off + cb_loc[k]);
      cpu.interp_targets.push_back(cpu_iy[k] * _interposer_w + cpu_ix[k]);
    }
    _chiplets.push_back(cpu);
    node_off += 16;
    _nodes = node_off; // 272
  } else if(arch == "apu_272_8b") {
    // RC Fig. 13-right, 14d, 15, 16: 4x(8x8 GPU, 8B) + 1x(4x4 CPU, 4B) = 272 nodes, 8x4 interposer = 32 -> 304 routers
    _interposer_w = 8;
    _interposer_h = 4;
    int node_off = 0;
    int quad_ix[4] = {0, 4, 0, 4};
    int quad_iy[4] = {0, 0, 2, 2};
    int b_loc[8] = {
      2, 5, 16, 23,
      40, 47, 58, 61
    }; // 8 edge boundaries on 8x8 GPU chiplet (2 per edge)
    for(int c = 0; c < 4; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 8; cd.h = 8; cd.base_node = node_off; cd.num_nodes = 64; cd.is_cpu = false;
      for(int k = 0; k < 8; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        int ix = quad_ix[c] + (k % 4);
        int iy = quad_iy[c] + (k / 4);
        cd.interp_targets.push_back(iy * _interposer_w + ix);
      }
      _chiplets.push_back(cd);
      node_off += 64;
    }
    ChipletDesc cpu;
    cpu.id = 4; cpu.w = 4; cpu.h = 4; cpu.base_node = node_off; cpu.num_nodes = 16; cpu.is_cpu = true;
    int cb_loc[4] = {5, 6, 9, 10};
    int cpu_ix[4] = {3, 4, 3, 4};
    int cpu_iy[4] = {1, 1, 2, 2};
    for(int k = 0; k < 4; ++k) {
      cpu.boundaries.push_back(node_off + cb_loc[k]);
      cpu.interp_targets.push_back(cpu_iy[k] * _interposer_w + cpu_ix[k]);
    }
    _chiplets.push_back(cpu);
    node_off += 16;
    _nodes = node_off; // 272
  } else if(arch == "dfbm_4x4_unif") {
    // DFBM Fig. 9 uniform: 4x(4x4 chiplet) = 64 nodes, 4x4 interposer = 16 routers -> 80 routers, 16 VLs
    _interposer_w = 4;
    _interposer_h = 4;
    int node_off = 0;
    int quad_ix[4] = {0, 2, 0, 2};
    int quad_iy[4] = {0, 0, 2, 2};
    int b_loc[4] = {5, 6, 9, 10}; // symmetric 4 boundaries per chiplet
    for(int c = 0; c < 4; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 4; cd.h = 4; cd.base_node = node_off; cd.num_nodes = 16; cd.is_cpu = false;
      for(int k = 0; k < 4; ++k) {
        cd.boundaries.push_back(node_off + b_loc[k]);
        int ix = quad_ix[c] + (k % 2);
        int iy = quad_iy[c] + (k / 2);
        cd.interp_targets.push_back(iy * _interposer_w + ix);
      }
      _chiplets.push_back(cd);
      node_off += 16;
    }
    _nodes = node_off; // 64
  } else if(arch == "dfbm_4x4_nonunif") {
    // DFBM Fig. 9 non-uniform: 4x(4x4 chiplet) = 64 nodes, 4x4 interposer = 16 routers, 12 asymmetric VLs (3/chiplet)
    _interposer_w = 4;
    _interposer_h = 4;
    int node_off = 0;
    // Clustered corner placement matching Chiplet 0 in DFBM Fig. 9 (floorplan constraint / missing 4th VL)
    int b_loc[4][3] = {
      {0, 1, 4},     // Chiplet 0: top-left corner (0,0),(1,0),(0,1)
      {2, 3, 7},     // Chiplet 1: top-right corner (2,0),(3,0),(3,1)
      {8, 12, 13},   // Chiplet 2: bottom-left corner (0,2),(0,3),(1,3)
      {11, 14, 15}   // Chiplet 3: bottom-right corner (3,2),(2,3),(3,3)
    };
    int i_loc[4][3] = {
      {0, 1, 4},     // Interposer (0,0),(1,0),(0,1)
      {2, 3, 7},     // Interposer (2,0),(3,0),(3,1)
      {8, 12, 13},   // Interposer (0,2),(0,3),(1,3)
      {11, 14, 15}   // Interposer (3,2),(2,3),(3,3)
    };
    for(int c = 0; c < 4; ++c) {
      ChipletDesc cd;
      cd.id = c; cd.w = 4; cd.h = 4; cd.base_node = node_off; cd.num_nodes = 16; cd.is_cpu = false;
      for(int k = 0; k < 3; ++k) {
        cd.boundaries.push_back(node_off + b_loc[c][k]);
        cd.interp_targets.push_back(i_loc[c][k]);
      }
      _chiplets.push_back(cd);
      node_off += 16;
    }
    _nodes = node_off; // 64
  } else {
    Error("Unknown chiplet_arch: " + arch);
  }

  _interposer_base = _nodes;
  int interp_routers = _interposer_w * _interposer_h;
  _size = _nodes + interp_routers;

  // Convert relative interposer target indices into global router IDs
  for(size_t c = 0; c < _chiplets.size(); ++c) {
    for(size_t k = 0; k < _chiplets[c].interp_targets.size(); ++k) {
      _chiplets[c].interp_targets[k] += _interposer_base;
    }
  }
}

void ChipletBridgeNet::_ComputeSize(const Configuration &config)
{
  _arch = config.GetStr("chiplet_arch");
  string bm = config.GetStr("bridge_mode");
  if(bm == "rc")        _bridge_mode = BRIDGE_RC;
  else if(bm == "itb")  _bridge_mode = BRIDGE_ITB;
  else if(bm == "dfbm") _bridge_mode = BRIDGE_DFBM;
  else                  _bridge_mode = BRIDGE_NONE;

  _rc_buf_size          = config.GetInt("rc_buf_size");
  _opic_enabled         = (config.GetInt("opic_enabled") > 0);
  _rc_adaptive          = (config.GetInt("rc_adaptive") > 0);
  _interposer_extra_vcs = config.GetInt("interposer_extra_vcs");
  _interposer_latency   = config.GetInt("interposer_latency");
  _vertical_latency     = config.GetInt("vertical_latency");
  _num_vns              = max(1, config.GetInt("num_vns"));
  _total_vcs            = config.GetInt("num_vcs");
  _dfbm_shared          = (config.GetInt("dfbm_shared") > 0);
  _dfbm_cong_thresh     = max(1, config.GetInt("dfbm_cong_thresh"));
  _dfbm_prealloc_credits = max(1, config.GetInt("dfbm_prealloc_credits"));
  _coherence_mode       = (config.GetInt("coherence_mode") > 0);

  _report_router_residency = (config.GetInt("report_router_residency") > 0);
  _report_link_util        = (config.GetInt("report_link_util") > 0);
  _report_hop_energy       = (config.GetInt("report_hop_energy") > 0);

  if(_interposer_extra_vcs > 0) {
    _chiplet_vcs = max(1, _total_vcs - _interposer_extra_vcs);
    _vcs_per_vn = max(1, _chiplet_vcs / _num_vns);
  } else {
    _chiplet_vcs = _total_vcs;
    _vcs_per_vn = max(1, _total_vcs / _num_vns);
  }

  _SetupArchitecture(_arch);

  // Count exact number of directed inter-router channels
  int ch = 0;
  for(size_t c = 0; c < _chiplets.size(); ++c) {
    int w = _chiplets[c].w, h = _chiplets[c].h;
    ch += 2 * ((w - 1) * h + w * (h - 1));          // intra-chiplet mesh links
    ch += 2 * (int)_chiplets[c].boundaries.size();  // vertical Down + Up links
  }
  ch += 2 * ((_interposer_w - 1) * _interposer_h + _interposer_w * (_interposer_h - 1));
  _channels = ch;
}

void ChipletBridgeNet::_BuildNet(const Configuration &config)
{
  _node_chip.assign(_size, -1);
  _rx.assign(_size, 0);
  _ry.assign(_size, 0);
  _is_boundary.assign(_size, false);
  _boundary_to_interp.assign(_size, -1);
  _local_port.assign(_size, -1);
  _boundary_vport.assign(_size, -1);
  _dir_port.assign(_size, vector<int>(4, -1));
  _interp_up_port.assign(_size, map<int, int>());

  // Populate coordinates and boundary mappings
  vector<vector<int> > interp_attached(_size);
  for(size_t c = 0; c < _chiplets.size(); ++c) {
    const ChipletDesc & cd = _chiplets[c];
    for(int ly = 0; ly < cd.h; ++ly) {
      for(int lx = 0; lx < cd.w; ++lx) {
        int rid = cd.base_node + ly * cd.w + lx;
        _node_chip[rid] = cd.id;
        _rx[rid] = lx;
        _ry[rid] = ly;
      }
    }
    for(size_t k = 0; k < cd.boundaries.size(); ++k) {
      int b = cd.boundaries[k];
      int ir = cd.interp_targets[k];
      _is_boundary[b] = true;
      _boundary_to_interp[b] = ir;
      interp_attached[ir].push_back(b);
    }
  }
  for(int iy = 0; iy < _interposer_h; ++iy) {
    for(int ix = 0; ix < _interposer_w; ++ix) {
      int ir = _interposer_base + iy * _interposer_w + ix;
      _rx[ir] = ix;
      _ry[ir] = iy;
    }
  }

  // First pass: assign exact port indices for every router (no dummy channels)
  vector<int> deg(_size, 0);
  for(size_t c = 0; c < _chiplets.size(); ++c) {
    const ChipletDesc & cd = _chiplets[c];
    for(int ly = 0; ly < cd.h; ++ly) {
      for(int lx = 0; lx < cd.w; ++lx) {
        int r = cd.base_node + ly * cd.w + lx;
        int p = 0;
        _local_port[r] = p++;
        if(lx + 1 < cd.w) _dir_port[r][0] = p++; // E
        if(lx - 1 >= 0)   _dir_port[r][1] = p++; // W
        if(ly + 1 < cd.h) _dir_port[r][2] = p++; // S
        if(ly - 1 >= 0)   _dir_port[r][3] = p++; // N
        if(_is_boundary[r]) _boundary_vport[r] = p++; // Down
        deg[r] = p;
      }
    }
  }
  for(int iy = 0; iy < _interposer_h; ++iy) {
    for(int ix = 0; ix < _interposer_w; ++ix) {
      int ir = _interposer_base + iy * _interposer_w + ix;
      int p = 0;
      if(ix + 1 < _interposer_w) _dir_port[ir][0] = p++; // E
      if(ix - 1 >= 0)            _dir_port[ir][1] = p++; // W
      if(iy + 1 < _interposer_h) _dir_port[ir][2] = p++; // S
      if(iy - 1 >= 0)            _dir_port[ir][3] = p++; // N
      for(size_t k = 0; k < interp_attached[ir].size(); ++k) {
        _interp_up_port[ir][interp_attached[ir][k]] = p++;
      }
      deg[ir] = p;
    }
  }

  // Allocate all routers
  for(int r = 0; r < _size; ++r) {
    ostringstream rname;
    if(r < _nodes) {
      rname << "chiplet_" << _node_chip[r] << "_r" << r;
    } else {
      rname << "interp_r" << (r - _interposer_base);
    }
    _routers[r] = Router::NewRouter(config, this, rname.str(), r, deg[r], deg[r]);
    _timed_modules.push_back(_routers[r]);
  }

  // Wire local injection/ejection channels on chiplet routers (port 0)
  for(int n = 0; n < _nodes; ++n) {
    _inject[n]->SetLatency(1);
    _inject_cred[n]->SetLatency(1);
    _eject[n]->SetLatency(1);
    _eject_cred[n]->SetLatency(1);
    _routers[n]->AddInputChannel(_inject[n], _inject_cred[n]);
    _routers[n]->AddOutputChannel(_eject[n], _eject_cred[n]);
  }

  // Helper: wire directed channel (u, u_out_port) -> (v, v_in_port)
  int cid = 0;
  // BookSim AddInputChannel/AddOutputChannel append in port order!
  // So we must connect channels in exact port index order per router!
  // Pre-allocate channel IDs for every directed edge (u -> v)
  vector<vector<int> > out_chan_id(_size);
  vector<vector<int> > in_chan_id(_size);
  for(int r = 0; r < _size; ++r) {
    out_chan_id[r].assign(deg[r], -1);
    in_chan_id[r].assign(deg[r], -1);
  }
  vector<int> chan_lat(_channels, 1);

  auto reg_edge = [&](int u, int u_port, int v, int v_port, int lat) {
    assert(cid < _channels);
    assert(u_port >= 0 && u_port < deg[u]);
    assert(v_port >= 0 && v_port < deg[v]);
    out_chan_id[u][u_port] = cid;
    in_chan_id[v][v_port] = cid;
    chan_lat[cid] = lat;
    ++cid;
  };

  // Chiplet horizontal links (latency 1)
  for(size_t c = 0; c < _chiplets.size(); ++c) {
    const ChipletDesc & cd = _chiplets[c];
    for(int ly = 0; ly < cd.h; ++ly) {
      for(int lx = 0; lx < cd.w; ++lx) {
        int u = cd.base_node + ly * cd.w + lx;
        if(lx + 1 < cd.w) {
          int v = u + 1;
          reg_edge(u, _dir_port[u][0], v, _dir_port[v][1], 1);
          reg_edge(v, _dir_port[v][1], u, _dir_port[u][0], 1);
        }
        if(ly + 1 < cd.h) {
          int v = u + cd.w;
          reg_edge(u, _dir_port[u][2], v, _dir_port[v][3], 1);
          reg_edge(v, _dir_port[v][3], u, _dir_port[u][2], 1);
        }
      }
    }
    // Vertical links (Down and Up)
    for(size_t k = 0; k < cd.boundaries.size(); ++k) {
      int b = cd.boundaries[k];
      int ir = cd.interp_targets[k];
      int bp = _boundary_vport[b];
      int ip = _interp_up_port[ir][b];
      reg_edge(b, bp, ir, ip, _vertical_latency);
      reg_edge(ir, ip, b, bp, _vertical_latency);
    }
  }

  // Interposer horizontal links
  for(int iy = 0; iy < _interposer_h; ++iy) {
    for(int ix = 0; ix < _interposer_w; ++ix) {
      int u = _interposer_base + iy * _interposer_w + ix;
      if(ix + 1 < _interposer_w) {
        int v = u + 1;
        reg_edge(u, _dir_port[u][0], v, _dir_port[v][1], _interposer_latency);
        reg_edge(v, _dir_port[v][1], u, _dir_port[u][0], _interposer_latency);
      }
      if(iy + 1 < _interposer_h) {
        int v = u + _interposer_w;
        reg_edge(u, _dir_port[u][2], v, _dir_port[v][3], _interposer_latency);
        reg_edge(v, _dir_port[v][3], u, _dir_port[u][2], _interposer_latency);
      }
    }
  }
  assert(cid == _channels);

  // Attach channels to routers in exact port index order (skipping port 0 on chiplet routers, already local)
  for(int r = 0; r < _size; ++r) {
    int start_p = (r < _nodes) ? 1 : 0;
    for(int p = start_p; p < deg[r]; ++p) {
      int ic = in_chan_id[r][p];
      int oc = out_chan_id[r][p];
      assert(ic >= 0 && oc >= 0);
      _chan[ic]->SetLatency(chan_lat[ic]);
      _chan_cred[ic]->SetLatency(chan_lat[ic]);
      _chan[oc]->SetLatency(chan_lat[oc]);
      _chan_cred[oc]->SetLatency(chan_lat[oc]);
      _routers[r]->AddInputChannel(_chan[ic], _chan_cred[ic]);
      _routers[r]->AddOutputChannel(_chan[oc], _chan_cred[oc]);
    }
  }

  // Configure bridge hooks on boundary routers & interposer upward ports
  int num_chips = (int)_chiplets.size();
  _dfbm_prealloc_avail.assign(num_chips, 0);
  _dfbm_reserved_passive.assign(num_chips, 0);
  _dfbm_chip_cvndb_used.assign(num_chips, 0);
  for(int c = 0; c < num_chips; ++c) {
    int nb = (int)_chiplets[c].boundaries.size();
    int per_b = _coherence_mode ? max(_dfbm_prealloc_credits, _rc_buf_size) : _rc_buf_size;
    int init_pre = (_rc_buf_size > 0) ? (nb * max(1, per_b)) : 1000000;
    _dfbm_prealloc_avail[c] = init_pre;
  }
  for(int r = 0; r < _nodes; ++r) {
    if(_is_boundary[r]) {
      _routers[r]->ConfigureBridge((int)_bridge_mode, _boundary_vport[r],
                                   _rc_buf_size, _num_vns, _dfbm_shared, _dfbm_cong_thresh);
      for(int vn = 0; vn < _num_vns; ++vn) {
        _rc_granted[make_pair(r, vn)] = 0;
      }
      _itb_used[r] = 0;
      _dfbm_inflight_vn[r].assign(_num_vns, 0);
      _dfbm_cvndb_used_total[r] = 0;
      _dfbm_cvndb_used_vn[r].assign(_num_vns, 0);
    }
  }
  for(int ir = _interposer_base; ir < _size; ++ir) {
    map<int, int> port_to_b;
    for(map<int, int>::const_iterator it = _interp_up_port[ir].begin();
        it != _interp_up_port[ir].end(); ++it) {
      port_to_b[it->second] = it->first;
    }
    _routers[ir]->SetInterposerUpPorts(port_to_b);
  }

  _BuildOPICTrees();
  _SolveMTRForAllChiplets();
  ResetBridgeStats();
}

void ChipletBridgeNet::_BuildOPICTrees()
{
  _opic_boundary.assign(_nodes, -1);
  _opic_depth.assign(_nodes, 0);

  for(size_t c = 0; c < _chiplets.size(); ++c) {
    const ChipletDesc & cd = _chiplets[c];
    for(int i = 0; i < cd.num_nodes; ++i) {
      int u = cd.base_node + i;
      int best_b = cd.boundaries[0];
      int best_d = INT_MAX;
      for(size_t k = 0; k < cd.boundaries.size(); ++k) {
        int b = cd.boundaries[k];
        int d = abs(_rx[u] - _rx[b]) + abs(_ry[u] - _ry[b]);
        if(d < best_d) {
          best_d = d;
          best_b = b;
        }
      }
      _opic_boundary[u] = best_b;
      // Match RC Fig. 5 & Sec. 6.4.1 OPIC n-ary tree depths:
      // d == 0 (boundary itself): 0 hops (0 delay)
      // d in [1,2]: 1 OPIC hop (2-cycle RTT)
      // d in [3,4]: 2 OPIC hops (4-cycle RTT)
      // d >= 5:     3 OPIC hops (6-cycle RTT)
      if(best_d == 0) _opic_depth[u] = 0;
      else if(best_d <= 2) _opic_depth[u] = 1;
      else if(best_d <= 4) _opic_depth[u] = 2;
      else _opic_depth[u] = 3;
    }
  }
}

void ChipletBridgeNet::_SolveMTRForAllChiplets()
{
  _mtr_out_boundary.assign(_nodes, -1);
  _mtr_in_boundaries.assign(_nodes, vector<int>());
  _mtr_prohibited_turns = 0;

  for(size_t c = 0; c < _chiplets.size(); ++c) {
    _SolveMTRForChiplet(_chiplets[c]);
  }
}

void ChipletBridgeNet::_SolveMTRForChiplet(const ChipletDesc &cd)
{
  int const w = cd.w;
  int const h = cd.h;
  int const n = w * h;
  int const nb = (int)cd.boundaries.size();
  vector<int> b_local(nb);
  for(int k = 0; k < nb; ++k) {
    b_local[k] = cd.boundaries[k] - cd.base_node;
  }

  auto xy_path = [&](int s, int d) {
    vector<int> p;
    p.push_back(s);
    int x = s % w, y = s / w;
    int gx = d % w, gy = d / w;
    while(x != gx) { x += (x < gx ? 1 : -1); p.push_back(y * w + x); }
    while(y != gy) { y += (y < gy ? 1 : -1); p.push_back(y * w + x); }
    return p;
  };

  // Trivial case: every node in chiplet is a boundary router (e.g., 2x2 CPU chiplet)
  if(nb == n) {
    for(int u = 0; u < n; ++u) {
      int gu = cd.base_node + u;
      _mtr_out_boundary[gu] = gu;
      _mtr_in_boundaries[gu].push_back(gu);
    }
    return;
  }

  // Assign integer IDs to directed channels in chiplet + ABSTRACT (-1)
  // Channel encoded as pair(u, v), with u=-1 for (ABSTRACT->b), v=-1 for (b->ABSTRACT)
  map<pair<int,int>, int> chan_id;
  auto get_cid = [&](int u, int v) {
    pair<int,int> key(u, v);
    map<pair<int,int>, int>::iterator it = chan_id.find(key);
    if(it != chan_id.end()) return it->second;
    int id = (int)chan_id.size();
    chan_id[key] = id;
    return id;
  };

  // Precompute intra-chiplet XY CDG edges
  vector<pair<int,int> > intra_edges;
  set<pair<int,int> > intra_set;
  for(int s = 0; s < n; ++s) {
    for(int d = 0; d < n; ++d) {
      if(s == d) continue;
      vector<int> p = xy_path(s, d);
      for(size_t i = 0; i + 2 < p.size(); ++i) {
        int c1 = get_cid(p[i], p[i+1]);
        int c2 = get_cid(p[i+1], p[i+2]);
        if(intra_set.insert(make_pair(c1, c2)).second) {
          intra_edges.push_back(make_pair(c1, c2));
        }
      }
    }
  }
  for(int k = 0; k < nb; ++k) {
    get_cid(-1, b_local[k]);
    get_cid(b_local[k], -1);
  }

  // Candidate boundary turns: (is_inbound, b_idx, neighbor_local)
  struct CandTurn {
    bool is_inbound;
    int b_idx;
    int b_node;
    int nb_node;
    int c_from;
    int c_to;
  };
  vector<CandTurn> cands;
  int dx[4] = {1, -1, 0, 0};
  int dy[4] = {0, 0, 1, -1};
  for(int k = 0; k < nb; ++k) {
    int b = b_local[k];
    int bx = b % w, by = b / w;
    for(int dir = 0; dir < 4; ++dir) {
      int nx = bx + dx[dir], ny = by + dy[dir];
      if(nx < 0 || nx >= w || ny < 0 || ny >= h) continue;
      int nb_node = ny * w + nx;
      CandTurn t_in  = {true,  k, b, nb_node, get_cid(-1, b), get_cid(b, nb_node)};
      CandTurn t_out = {false, k, b, nb_node, get_cid(nb_node, b), get_cid(b, -1)};
      cands.push_back(t_in);
      cands.push_back(t_out);
    }
  }
  int const num_chans = (int)chan_id.size();
  vector<bool> prohib(cands.size(), false);

  // Lookup map from (is_inbound, b_idx, nb_node) -> cand index
  map<pair<int, pair<int,int> >, int> cand_map;
  for(size_t i = 0; i < cands.size(); ++i) {
    cand_map[make_pair(cands[i].is_inbound ? 1 : 0, make_pair(cands[i].b_idx, cands[i].nb_node))] = (int)i;
  }

  // Precompute first/last hop for every (b_idx, node)
  vector<vector<int> > in_turn_idx(nb, vector<int>(n, -1));
  vector<vector<int> > out_turn_idx(nb, vector<int>(n, -1));
  vector<vector<int> > dist_b(nb, vector<int>(n, 0));
  for(int k = 0; k < nb; ++k) {
    int b = b_local[k];
    for(int u = 0; u < n; ++u) {
      dist_b[k][u] = abs((u % w) - (b % w)) + abs((u / w) - (b / w));
      if(u != b) {
        vector<int> pin = xy_path(b, u);
        in_turn_idx[k][u] = cand_map[make_pair(1, make_pair(k, pin[1]))];
        vector<int> pout = xy_path(u, b);
        out_turn_idx[k][u] = cand_map[make_pair(0, make_pair(k, pout[pout.size() - 2]))];
      }
    }
  }

  auto check_reachable = [&](const vector<bool> &pr) -> bool {
    for(int u = 0; u < n; ++u) {
      bool ok_in = false, ok_out = false;
      for(int k = 0; k < nb; ++k) {
        int ti = in_turn_idx[k][u];
        if(ti < 0 || !pr[ti]) ok_in = true;
        int to = out_turn_idx[k][u];
        if(to < 0 || !pr[to]) ok_out = true;
      }
      if(!ok_in || !ok_out) return false;
    }
    return true;
  };

  auto count_cyclic_nodes = [&](const vector<bool> &pr, vector<bool> &in_cycle_out) -> int {
    vector<vector<int> > adj(num_chans);
    vector<int> indeg(num_chans, 0);
    set<pair<int,int> > seen;
    auto add_e = [&](int a, int b) {
      if(seen.insert(make_pair(a, b)).second) {
        adj[a].push_back(b);
        indeg[b]++;
      }
    };
    for(size_t i = 0; i < intra_edges.size(); ++i) {
      add_e(intra_edges[i].first, intra_edges[i].second);
    }
    // Composable abstract interposer clique
    for(int k1 = 0; k1 < nb; ++k1) {
      int co = get_cid(b_local[k1], -1);
      for(int k2 = 0; k2 < nb; ++k2) {
        int ci = get_cid(-1, b_local[k2]);
        add_e(co, ci);
      }
    }
    // Active boundary turns
    for(size_t i = 0; i < cands.size(); ++i) {
      if(!pr[i]) {
        add_e(cands[i].c_from, cands[i].c_to);
      }
    }
    queue<int> q;
    for(int i = 0; i < num_chans; ++i) {
      if(indeg[i] == 0) q.push(i);
    }
    int popped = 0;
    vector<bool> dead(num_chans, false);
    while(!q.empty()) {
      int u = q.front(); q.pop();
      dead[u] = true;
      ++popped;
      for(size_t j = 0; j < adj[u].size(); ++j) {
        int v = adj[u][j];
        if(--indeg[v] == 0) q.push(v);
      }
    }
    in_cycle_out.assign(num_chans, false);
    int rem = 0;
    for(int i = 0; i < num_chans; ++i) {
      if(!dead[i]) { in_cycle_out[i] = true; ++rem; }
    }
    return rem;
  };

  // Greedy composable TRA (Yin et al., ISCA 2018)
  vector<bool> in_cyc;
  int cyc_rem = count_cyclic_nodes(prohib, in_cyc);
  while(cyc_rem > 0) {
    int best_cand = -1;
    int best_rem = cyc_rem;
    int best_tie = INT_MAX;

    for(size_t i = 0; i < cands.size(); ++i) {
      if(prohib[i]) continue;
      if(!in_cyc[cands[i].c_from] || !in_cyc[cands[i].c_to]) continue;
      prohib[i] = true;
      if(check_reachable(prohib)) {
        vector<bool> tmp_cyc;
        int r = count_cyclic_nodes(prohib, tmp_cyc);
        // Count how many nodes lose their closest boundary if we prohibit i
        int cost = 0;
        for(int u = 0; u < n; ++u) {
          if(cands[i].is_inbound && in_turn_idx[cands[i].b_idx][u] == (int)i) ++cost;
          if(!cands[i].is_inbound && out_turn_idx[cands[i].b_idx][u] == (int)i) ++cost;
        }
        if(r < best_rem || (r == best_rem && cost < best_tie)) {
          best_rem = r;
          best_tie = cost;
          best_cand = (int)i;
        }
      }
      prohib[i] = false;
    }

    if(best_cand < 0) {
      // Fallback: pick any cyclic boundary turn keeping reachability
      for(size_t i = 0; i < cands.size(); ++i) {
        if(prohib[i]) continue;
        prohib[i] = true;
        if(check_reachable(prohib)) {
          best_cand = (int)i;
          break;
        }
        prohib[i] = false;
      }
    }
    assert(best_cand >= 0);
    prohib[best_cand] = true;
    ++_mtr_prohibited_turns;
    cyc_rem = count_cyclic_nodes(prohib, in_cyc);
  }
  assert(cyc_rem == 0);
  assert(check_reachable(prohib));

  // Populate per-node MTR outbound & inbound legal boundaries
  for(int u = 0; u < n; ++u) {
    int gu = cd.base_node + u;
    int best_out = -1;
    int best_out_d = INT_MAX;
    for(int k = 0; k < nb; ++k) {
      int to = out_turn_idx[k][u];
      if(to < 0 || !prohib[to]) {
        if(dist_b[k][u] < best_out_d) {
          best_out_d = dist_b[k][u];
          best_out = cd.boundaries[k];
        }
      }
      int ti = in_turn_idx[k][u];
      if(ti < 0 || !prohib[ti]) {
        _mtr_in_boundaries[gu].push_back(cd.boundaries[k]);
      }
    }
    assert(best_out >= 0);
    assert(!_mtr_in_boundaries[gu].empty());
    _mtr_out_boundary[gu] = best_out;
  }
}

int ChipletBridgeNet::NodeToChiplet(int node) const
{
  assert(node >= 0 && node < _nodes);
  return _node_chip[node];
}

int ChipletBridgeNet::GetInterposerUpPort(int ir, int boundary_rid) const
{
  assert(ir >= _interposer_base && ir < _size);
  map<int, int>::const_iterator it = _interp_up_port[ir].find(boundary_rid);
  assert(it != _interp_up_port[ir].end());
  return it->second;
}

int ChipletBridgeNet::GetChipletDist(int a, int b) const
{
  return abs(_rx[a] - _rx[b]) + abs(_ry[a] - _ry[b]);
}

int ChipletBridgeNet::GetMTRBoundaryOut(int src) const
{
  assert(src >= 0 && src < _nodes);
  return _mtr_out_boundary[src];
}

int ChipletBridgeNet::GetMTRBoundaryIn(int dst, int src_interp_r) const
{
  assert(dst >= 0 && dst < _nodes);
  const vector<int> & cands = _mtr_in_boundaries[dst];
  assert(!cands.empty());
  int best_b = cands[0];
  int best_cost = INT_MAX;
  for(size_t i = 0; i < cands.size(); ++i) {
    int b = cands[i];
    int ir = _boundary_to_interp[b];
    // MTR selects minimum total route (interposer + inside dest chiplet) among legal boundaries (RC Sec. 6.1.2)
    int cost = (abs(_rx[ir] - _rx[src_interp_r]) + abs(_ry[ir] - _ry[src_interp_r]))
             + (abs(_rx[b] - _rx[dst]) + abs(_ry[b] - _ry[dst]));
    if(cost < best_cost) {
      best_cost = cost;
      best_b = b;
    }
  }
  return best_b;
}

int ChipletBridgeNet::GetChipletClosestBoundaryToInterp(int dst_chip, int src_interp) const
{
  const ChipletDesc & cd = _chiplets[dst_chip];
  int best_b = cd.boundaries[0];
  int best_d = INT_MAX;
  for(size_t k = 0; k < cd.boundaries.size(); ++k) {
    int ir = cd.interp_targets[k];
    int d = abs(_rx[ir] - _rx[src_interp]) + abs(_ry[ir] - _ry[src_interp]);
    if(d < best_d) {
      best_d = d;
      best_b = cd.boundaries[k];
    }
  }
  return best_b;
}

int ChipletBridgeNet::GetChipletBestBoundaryForDest(int dst_node, int src_interp) const
{
  int dst_chip = _node_chip[dst_node];
  const ChipletDesc & cd = _chiplets[dst_chip];
  int best_b = cd.boundaries[0];
  int best_d = INT_MAX;
  for(size_t k = 0; k < cd.boundaries.size(); ++k) {
    int b = cd.boundaries[k];
    int ir = cd.interp_targets[k];
    int d = abs(_rx[ir] - _rx[src_interp]) + abs(_ry[ir] - _ry[src_interp])
          + abs(_rx[b] - _rx[dst_node]) + abs(_ry[b] - _ry[dst_node]);
    if(d < best_d) {
      best_d = d;
      best_b = b;
    }
  }
  return best_b;
}

//------------------------------------------------------------------------------
// Cycle-accurate Bridge / OPIC / ITB / DFBM Controllers
//------------------------------------------------------------------------------

void ChipletBridgeNet::StepBridgeControllers(int cur_time)
{
  if(_bridge_mode != BRIDGE_RC) {
    return;
  }

  // Process OPIC pending queues at every boundary router (root arbiter grants in FIFO/RR order)
  for(map<pair<int, int>, deque<OPICRequest> >::iterator it = _opic_pending.begin();
      it != _opic_pending.end(); ++it) {
    int const b_rid = it->first.first;
    int const vn = it->first.second;
    deque<OPICRequest> & q = it->second;
    int & granted = _rc_granted[make_pair(b_rid, vn)];
    while(!q.empty() && q.front().arrive_time <= cur_time) {
      if(_rc_buf_size > 0 && granted >= _rc_buf_size) {
        break;
      }
      OPICRequest req = q.front();
      q.pop_front();
      ++granted;
      int depth = _opic_enabled ? _opic_depth[req.src_node] : 0;
      _opic_grant_ready_time[req.pid] = cur_time + depth;
      ++_opic_msgs; // RESP message
    }
  }
}

bool ChipletBridgeNet::CanInjectPacket(int src_node, Flit *head, int cur_time)
{
  assert(head && head->head);
  int const src_chip = _node_chip[src_node];
  int const dst_chip = _node_chip[head->dest];
  head->is_outbound = (src_chip != dst_chip);

  if(!head->is_outbound) {
    // Intra-chiplet packets NEVER require OPIC or DFBM injection gating!
    if(head->req_time < 0) head->req_time = cur_time;
    return true;
  }

  if(_bridge_mode == BRIDGE_RC) {
    int const b_rid = _opic_boundary[src_node];
    int const vn = (head->vn >= 0 && head->vn < _num_vns) ? head->vn : 0;

    if(head->req_time < 0) {
      head->req_time = cur_time;
    }

    // Infinite rc_buffer -> zero OPIC delay (RC Sec. 6.4.2: "infinite rc_buffer, where OPIC delay is zero")
    if(_rc_buf_size == 0) {
      return true;
    }

    // Boundary router itself checks local rc_buffer directly (RC Fig. 3 caption: no NI change at boundary)
    if(src_node == b_rid) {
      int & granted = _rc_granted[make_pair(b_rid, vn)];
      if(granted < _rc_buf_size) {
        ++granted;
        _opic_grant_ready_time[head->pid] = cur_time;
        return true;
      }
      return false;
    }

    // Check if grant has already arrived at source node
    map<int, int>::iterator git = _opic_grant_ready_time.find(head->pid);
    if(git != _opic_grant_ready_time.end()) {
      return (cur_time >= git->second);
    }

    // Issue REQ up the OPIC tree once when packet reaches NI head
    if(_opic_req_sent.count(head->pid) == 0) {
      _opic_req_sent.insert(head->pid);
      int depth = _opic_enabled ? _opic_depth[src_node] : 0;
      OPICRequest req;
      req.arrive_time = cur_time + depth;
      req.src_node = src_node;
      req.pid = head->pid;
      req.cl = head->cl;
      req.vn = vn;
      _opic_pending[make_pair(b_rid, vn)].push_back(req);
      ++_opic_msgs; // REQ message
    }
    return false;
  }

  if(_bridge_mode == BRIDGE_DFBM) {
    if(head->req_time < 0) head->req_time = cur_time;
    // DFBM Rule 1 & Rule 4:
    // - Out-Fwd-Req (vn=1) & Out-Rsp (vn=2) are unregulated (Rule 4: credits pre-reserved on In-Req).
    // - Out-Req (vn=0) uses pre-allocated credits negotiated per chiplet with DFBM CM (Rule 1).
    if(_rc_buf_size == 0) {
      return true; // Infinite CVN-DB
    }
    if(head->vn == 0) {
      int const cid = _node_chip[src_node];
      if(_dfbm_prealloc_avail[cid] <= 0) {
        ++_dfbm_cm_blocks;
        return false;
      }
    }
    return true;
  }

  if(head->req_time < 0) head->req_time = cur_time;
  return true;
}

void ChipletBridgeNet::OnPacketInjected(int src_node, Flit *head, int cur_time)
{
  if(!head->is_outbound) return;
  if(_bridge_mode == BRIDGE_RC) {
    _opic_grant_ready_time.erase(head->pid);
    _opic_req_sent.erase(head->pid);
  } else if(_bridge_mode == BRIDGE_DFBM && _rc_buf_size > 0) {
    int const cid = _node_chip[src_node];
    int const b_rid = _opic_boundary[src_node];
    int const vn = (head->vn >= 0 && head->vn < _num_vns) ? head->vn : 0;
    if(vn == 0) {
      if(_dfbm_prealloc_avail[cid] > 0) {
        --_dfbm_prealloc_avail[cid];
      }
    }
    ++_dfbm_inflight_vn[b_rid][vn];
  }
}

bool ChipletBridgeNet::CanAdmitDFBMBuffer(int b_rid, int vn, int used_total, const vector<int> &used_vn) const
{
  if(_rc_buf_size == 0) return true; // Infinite CVN-DB
  int v = (vn >= 0 && vn < _num_vns) ? vn : 0;
  if(!_dfbm_shared) {
    // Dedicated per-VN deadlock buffer (DFBM Fig. 16): each VN gets its own _rc_buf_size pool
    return used_vn[v] < _rc_buf_size;
  }
  // Shared CVN-DB with Rule 5 strict priority: Out-Rsp (VN2) > Out-Fwd-Req (VN1) > Out-Req (VN0)
  if(used_total >= _rc_buf_size) return false;
  if(v == _num_vns - 1) {
    // Highest priority (Out-Rsp) gains immediate admission whenever any slot is free
    return true;
  }
  int reserved_higher = 0;
  map<int, vector<int> >::const_iterator it = _dfbm_inflight_vn.find(b_rid);
  for(int hv = v + 1; hv < _num_vns; ++hv) {
    int infl = (it != _dfbm_inflight_vn.end() && hv < (int)it->second.size()) ? it->second[hv] : 0;
    int need = min(infl, 1);
    reserved_higher += need;
  }
  return (used_total + reserved_higher) < _rc_buf_size;
}

bool ChipletBridgeNet::CanAdmitDFBMInbound(int b_rid, const Flit *f) const
{
  if(_bridge_mode != BRIDGE_DFBM || _rc_buf_size == 0) return true;
  if(!_coherence_mode) return true;
  // Rule 2: In-Rsp (VN2) is terminal and completely unregulated
  if(f->vn >= _num_vns - 1) return true;
  // Rule 3: In-Req (VN0) and In-Fwd-Req (VN1) require P_max reserved credits in chiplet's DFBM CVN-DB
  int const cid = _node_chip[b_rid];
  int const nb = (int)_chiplets[cid].boundaries.size();
  int const p_max = (f->vn == 1 && f->coh_type == 3) ? 2 : 1; // VN1 Inv -> K=2; VN0 Req / VN1 Fwd -> 1
  int const chip_cap = nb * (_dfbm_shared ? _rc_buf_size : (_rc_buf_size * _num_vns));
  return (_dfbm_chip_cvndb_used[cid] + _dfbm_reserved_passive[cid] + p_max) <= chip_cap;
}

void ChipletBridgeNet::OnDFBMInboundAdmitted(int b_rid, Flit *f)
{
  if(_bridge_mode != BRIDGE_DFBM || _rc_buf_size == 0 || !_coherence_mode) return;
  if(f->vn < _num_vns - 1 && !f->cm_reserved) {
    int const cid = _node_chip[b_rid];
    int const p_max = (f->vn == 1 && f->coh_type == 3) ? 2 : 1;
    _dfbm_reserved_passive[cid] += p_max;
    f->cm_reserved = true;
  }
}

void ChipletBridgeNet::OnOutboundEnterBridge(int b_rid, const Flit *f, bool bypassed)
{
  if(_bridge_mode == BRIDGE_DFBM) {
    int const cid = _node_chip[b_rid];
    int const vn = (f && f->vn >= 0 && f->vn < _num_vns) ? f->vn : 0;
    if(bypassed) {
      ++_dfbm_bypass_pkts;
      if(_dfbm_inflight_vn[b_rid][vn] > 0) --_dfbm_inflight_vn[b_rid][vn];
      if(_rc_buf_size > 0) {
        if(vn == 0 && !_coherence_mode) {
          int max_pre = (int)_chiplets[cid].boundaries.size() * max(1, _rc_buf_size);
          if(_dfbm_prealloc_avail[cid] < max_pre) ++_dfbm_prealloc_avail[cid];
        } else if(vn > 0 && _coherence_mode) {
          if(_dfbm_reserved_passive[cid] > 0) --_dfbm_reserved_passive[cid];
        }
      }
      return;
    }
    ++_dfbm_buffered_pkts;
    ++_dfbm_cvndb_used_total[b_rid];
    ++_dfbm_cvndb_used_vn[b_rid][vn];
    ++_dfbm_chip_cvndb_used[cid];
  } else if(_bridge_mode == BRIDGE_ITB && f != NULL) {
    int hops = GetChipletDist(f->src, b_rid) + 1;
    RecordITBAck(hops);
  }
}

void ChipletBridgeNet::OnOutboundExitBridge(int b_rid, const Flit *f)
{
  int const vn = (f->vn >= 0 && f->vn < _num_vns) ? f->vn : 0;
  if(_bridge_mode == BRIDGE_RC) {
    int & granted = _rc_granted[make_pair(b_rid, vn)];
    if(granted > 0) --granted;
  } else if(_bridge_mode == BRIDGE_ITB) {
    if(_itb_used[b_rid] > 0) --_itb_used[b_rid];
  } else if(_bridge_mode == BRIDGE_DFBM) {
    int const cid = _node_chip[b_rid];
    if(_dfbm_cvndb_used_total[b_rid] > 0) --_dfbm_cvndb_used_total[b_rid];
    if(_dfbm_cvndb_used_vn[b_rid][vn] > 0) --_dfbm_cvndb_used_vn[b_rid][vn];
    if(_dfbm_chip_cvndb_used[cid] > 0) --_dfbm_chip_cvndb_used[cid];
    if(_dfbm_inflight_vn[b_rid][vn] > 0) --_dfbm_inflight_vn[b_rid][vn];
    if(_rc_buf_size > 0) {
      if(vn == 0 && !_coherence_mode) {
        int max_pre = (int)_chiplets[cid].boundaries.size() * max(1, _rc_buf_size);
        if(_dfbm_prealloc_avail[cid] < max_pre) ++_dfbm_prealloc_avail[cid];
      } else if(vn > 0 && _coherence_mode) {
        if(_dfbm_reserved_passive[cid] > 0) --_dfbm_reserved_passive[cid];
      }
    }
  }
}

void ChipletBridgeNet::OnPacketRetired(const Flit *head, int cur_time)
{
  if(_bridge_mode == BRIDGE_DFBM && _coherence_mode && _rc_buf_size > 0) {
    // When In-Rsp arrives at the original requester chiplet, release 1 Pre-Allocated Credit (Rule 1)
    if(head->vn == _num_vns - 1) {
      int dst_node = head->dest;
      if(dst_node >= 0 && dst_node < _nodes) {
        int cid = _node_chip[dst_node];
        int max_pre = (int)_chiplets[cid].boundaries.size() * max(_dfbm_prealloc_credits, _rc_buf_size);
        if(_dfbm_prealloc_avail[cid] < max_pre) ++_dfbm_prealloc_avail[cid];
      }
    }
    // If an intra-chiplet reaction happened for a remote In-Req (e.g., dir sent Rsp to local node),
    // release the passive reserved credit on that chiplet so no credit ever leaks!
    if(!head->is_outbound && head->vn > 0) {
      int cid = _node_chip[head->src];
      if(_dfbm_reserved_passive[cid] > 0) --_dfbm_reserved_passive[cid];
    }
  }
}

void ChipletBridgeNet::ReleaseDummyCredit(int chip_node)
{
  if(_bridge_mode == BRIDGE_DFBM && _coherence_mode && _rc_buf_size > 0) {
    if(chip_node >= 0 && chip_node < _nodes) {
      int cid = _node_chip[chip_node];
      if(_dfbm_reserved_passive[cid] > 0) --_dfbm_reserved_passive[cid];
    }
  }
}

bool ChipletBridgeNet::TryReserveITB(int b_rid)
{
  if(_rc_buf_size == 0 || _itb_used[b_rid] < _rc_buf_size) {
    ++_itb_used[b_rid];
    return true;
  }
  return false;
}

void ChipletBridgeNet::OnITBDropFlit(int b_rid, Flit *f, int cur_time)
{
  f->bridge_slot = -1;
  vector<Flit *> & vec = _itb_dropping[f->pid];
  vec.push_back(f);
  if(f->tail) {
    int src = f->src;
    int cl = f->cl;
    int nack_hops = GetChipletDist(src, b_rid) + 1;
    int nack_delay = nack_hops * 2 + 2; // NACK traverses back to source NI
    ITBRetransmitItem item;
    item.ready_time = cur_time + nack_delay;
    item.src_node = src;
    item.cl = cl;
    item.flits.swap(vec);
    for(size_t i = 0; i < item.flits.size(); ++i) {
      item.flits[i]->vc = -1;
      item.flits[i]->hops += nack_hops;
    }
    _itb_retransmit_q[src].push_back(item);
    _itb_dropping.erase(f->pid);
    ++_itb_drops;
    ++_itb_nacks;
    _itb_ctrl_hops += nack_hops;
  }
}

bool ChipletBridgeNet::HasITBRetransmit(int src_node, int cur_time) const
{
  map<int, deque<ITBRetransmitItem> >::const_iterator it = _itb_retransmit_q.find(src_node);
  if(it == _itb_retransmit_q.end() || it->second.empty()) return false;
  return it->second.front().ready_time <= cur_time;
}

ITBRetransmitItem ChipletBridgeNet::PopITBRetransmit(int src_node)
{
  ITBRetransmitItem item = _itb_retransmit_q[src_node].front();
  _itb_retransmit_q[src_node].pop_front();
  return item;
}

void ChipletBridgeNet::ResetBridgeStats()
{
  _opic_msgs = 0;
  _itb_acks = 0;
  _itb_nacks = 0;
  _itb_drops = 0;
  _itb_ctrl_hops = 0;
  _bridge_buf_accesses = 0;
  _dummy_packets = 0;
  _normal_packets = 0;
  _dfbm_bypass_pkts = 0;
  _dfbm_buffered_pkts = 0;
  _dfbm_cm_blocks = 0;
  for(int r = 0; r < _size; ++r) {
    if(_routers[r]) _routers[r]->ResetResidencyStats();
  }
}

void ChipletBridgeNet::DisplayBridgeStats(ostream &os, int total_cycles) const
{
  os << "=== ChipletBridge Stats ===" << endl;
  os << "MTR_prohibited_turns = " << _mtr_prohibited_turns << endl;
  os << "Bridge_OPIC_msgs = " << _opic_msgs << endl;
  os << "Bridge_ITB_drops = " << _itb_drops << endl;
  os << "Bridge_ITB_acks = " << _itb_acks << endl;
  os << "Bridge_ITB_nacks = " << _itb_nacks << endl;
  os << "Bridge_ITB_ctrl_hops = " << _itb_ctrl_hops << endl;
  os << "Bridge_buf_accesses = " << _bridge_buf_accesses << endl;
  os << "DFBM_bypass_pkts = " << _dfbm_bypass_pkts << endl;
  os << "DFBM_buffered_pkts = " << _dfbm_buffered_pkts << endl;
  os << "DFBM_cm_blocks = " << _dfbm_cm_blocks << endl;
  os << "DFBM_dummy_packets = " << _dummy_packets << endl;
  os << "DFBM_normal_packets = " << _normal_packets << endl;
  if(_normal_packets > 0) {
    os << "DFBM_dummy_pct = " << fixed << setprecision(4)
       << (100.0 * (double)_dummy_packets / (double)(_normal_packets + _dummy_packets)) << endl;
  }

  if(_report_hop_energy) {
    long long chip_flits = 0, vert_flits = 0, interp_flits = 0;
    for(int c = 0; c < _channels; ++c) {
      const FlitChannel * fc = _chan[c];
      const Router * sr = fc->GetSource();
      const Router * dr = fc->GetSink();
      long long act = 0;
      const vector<int> & av = fc->GetActivity();
      for(size_t i = 0; i < av.size(); ++i) act += av[i];
      bool s_int = (sr && sr->GetID() >= _interposer_base);
      bool d_int = (dr && dr->GetID() >= _interposer_base);
      if(s_int && d_int) interp_flits += act;
      else if(s_int != d_int) vert_flits += act;
      else chip_flits += act;
    }
    os << "Energy_chiplet_flit_hops = " << chip_flits << endl;
    os << "Energy_vertical_flit_hops = " << vert_flits << endl;
    os << "Energy_interposer_flit_hops = " << interp_flits << endl;
    os << "Energy_total_cycles = " << total_cycles << endl;
  }

  if(_report_router_residency) {
    os << "Router_residency_csv = ";
    for(int r = 0; r < _size; ++r) {
      if(r > 0) os << ",";
      os << fixed << setprecision(3) << _routers[r]->GetAvgResidencyLatency();
    }
    os << endl;
  }

  if(_report_link_util && total_cycles > 0) {
    os << "=== Link Utilization ===" << endl;
    for(int c = 0; c < _channels; ++c) {
      const FlitChannel * fc = _chan[c];
      const Router * sr = fc->GetSource();
      const Router * dr = fc->GetSink();
      if(!sr || !dr) continue;
      long long act = 0;
      const vector<int> & av = fc->GetActivity();
      for(size_t i = 0; i < av.size(); ++i) act += av[i];
      double util = 100.0 * (double)act / (double)total_cycles;
      int sid = sr->GetID(), did = dr->GetID();
      // Print vertical & interposer links (plus boundary-adjacent chiplet links)
      bool s_int = (sid >= _interposer_base);
      bool d_int = (did >= _interposer_base);
      if(s_int || d_int || _is_boundary[sid] || _is_boundary[did]) {
        os << "LINK_UTIL " << sid << " " << did << " " << fixed << setprecision(2) << util << endl;
      }
    }
  }
}

//------------------------------------------------------------------------------
// Routing Helpers & 7 Routing Algorithms
//------------------------------------------------------------------------------

void ChipletBridgeNet::_RouteXYStep(const Router *r, int cur_rid, int target_rid, bool adaptive,
                                    int vc_lo, int vc_hi, OutputSet *outputs) const
{
  int cx = _rx[cur_rid], cy = _ry[cur_rid];
  int tx = _rx[target_rid], ty = _ry[target_rid];
  int dir_x = (tx > cx) ? 0 : ((tx < cx) ? 1 : -1); // 0=E, 1=W
  int dir_y = (ty > cy) ? 2 : ((ty < cy) ? 3 : -1); // 2=S, 3=N

  if(adaptive && dir_x >= 0 && dir_y >= 0 && r != NULL) {
    // Dynamic Credit-based Adaptive Routing (RC Sec. 6.3, Fig. 13):
    // Select X or Y based on downstream free credits; ensure deadlock freedom inside mesh
    // via Duato-style escape VC (vc_lo = XY escape, vc_lo+1..vc_hi = adaptive XY/YX).
    int px = _dir_port[cur_rid][dir_x];
    int py = _dir_port[cur_rid][dir_y];
    int fx = r->GetFreeCreditForPort(px);
    int fy = r->GetFreeCreditForPort(py);
    if(vc_hi > vc_lo) {
      if(fy > fx) {
        outputs->AddRange(py, vc_lo + 1, vc_hi);
      } else {
        outputs->AddRange(px, vc_lo, vc_hi);
      }
      return;
    } else {
      // Single VC: West-First adaptive (deadlock-free with 1 VC!)
      if(dir_x == 1) { // Must go West first
        outputs->AddRange(px, vc_lo, vc_hi);
      } else if(fy > fx) {
        outputs->AddRange(py, vc_lo, vc_hi);
      } else {
        outputs->AddRange(px, vc_lo, vc_hi);
      }
      return;
    }
  }

  // Standard deterministic XY
  int dir = (dir_x >= 0) ? dir_x : dir_y;
  assert(dir >= 0);
  int port = _dir_port[cur_rid][dir];
  assert(port >= 0);
  outputs->AddRange(port, vc_lo, vc_hi);
}

static void GetVNRange(const ChipletBridgeNet *net, const Flit *f, bool in_interposer,
                       int &vn_lo, int &vn_hi)
{
  int vn = (f->vn >= 0 && f->vn < net->NumVNs()) ? f->vn : 0;
  if(in_interposer && net->InterposerExtraVCs() > 0 && net->NumVNs() == 1) {
    vn_lo = 0;
    vn_hi = net->ChipletVCs() + net->InterposerExtraVCs() - 1;
  } else {
    int vpv = net->NumVCsPerVN();
    vn_lo = vn * vpv;
    vn_hi = vn_lo + vpv - 1;
  }
}

void ChipletBridgeNet::RouteNaiveXY(const Router *r, const Flit *f, int in_channel,
                                    OutputSet *outputs, bool inject)
{
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);

  if(inject) {
    outputs->AddRange(-1, vn_lo, vn_hi);
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;
  int dst_chip = net->NodeToChiplet(dst);

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), vn_lo, vn_hi);
      } else {
        net->_RouteXYStep(r, cur, dst, false, vn_lo, vn_hi, outputs);
      }
    } else {
      int b_out = net->GetClosestBoundary(f->src);
      if(cur == b_out) {
        int iv_lo, iv_hi;
        GetVNRange(net, f, true, iv_lo, iv_hi);
        outputs->AddRange(net->GetBoundaryVPort(cur), iv_lo, iv_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, false, vn_lo, vn_hi, outputs);
      }
    }
  } else {
    int iv_lo, iv_hi;
    GetVNRange(net, f, true, iv_lo, iv_hi);
    if(f->dst_b < 0) {
      f->dst_b = net->GetOPICBoundary(dst);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), vn_lo, vn_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, false, iv_lo, iv_hi, outputs);
    }
  }
}

void ChipletBridgeNet::RouteMTR(const Router *r, const Flit *f, int in_channel,
                                OutputSet *outputs, bool inject)
{
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);

  if(inject) {
    outputs->AddRange(-1, vn_lo, vn_hi);
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;
  int dst_chip = net->NodeToChiplet(dst);

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), vn_lo, vn_hi);
      } else {
        net->_RouteXYStep(r, cur, dst, false, vn_lo, vn_hi, outputs);
      }
    } else {
      int b_out = net->GetMTRBoundaryOut(f->src);
      if(cur == b_out) {
        int iv_lo, iv_hi;
        GetVNRange(net, f, true, iv_lo, iv_hi);
        outputs->AddRange(net->GetBoundaryVPort(cur), iv_lo, iv_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, false, vn_lo, vn_hi, outputs);
      }
    }
  } else {
    int iv_lo, iv_hi;
    GetVNRange(net, f, true, iv_lo, iv_hi);
    if(f->dst_b < 0) {
      f->dst_b = net->GetMTRBoundaryIn(dst, cur);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), vn_lo, vn_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, false, iv_lo, iv_hi, outputs);
    }
  }
}

void ChipletBridgeNet::RouteVCSep(const Router *r, const Flit *f, int in_channel,
                                  OutputSet *outputs, bool inject)
{
  // RC Sec. 2.2.2 VC-SEP: first half of VCs for outbound inter-chiplet packets,
  // second half of VCs for inbound + intra-chiplet packets!
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);
  int count = vn_hi - vn_lo + 1;
  assert(count >= 2);
  int mid = vn_lo + count / 2;
  int out_lo = vn_lo, out_hi = mid - 1;
  int in_lo  = mid,   in_hi  = vn_hi;

  int src_chip = net->NodeToChiplet(f->src);
  int dst_chip = net->NodeToChiplet(f->dest);

  if(inject) {
    if(src_chip != dst_chip) {
      outputs->AddRange(-1, out_lo, out_hi);
    } else {
      outputs->AddRange(-1, in_lo, in_hi);
    }
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), in_lo, in_hi);
      } else {
        net->_RouteXYStep(r, cur, dst, false, in_lo, in_hi, outputs);
      }
    } else {
      int b_out = net->GetClosestBoundary(f->src);
      if(cur == b_out) {
        outputs->AddRange(net->GetBoundaryVPort(cur), out_lo, out_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, false, out_lo, out_hi, outputs);
      }
    }
  } else {
    if(f->dst_b < 0) {
      f->dst_b = net->GetOPICBoundary(dst);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      // Transition from outbound VC set to inbound VC set when going Up into destination chiplet!
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), in_lo, in_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, false, out_lo, out_hi, outputs);
    }
  }
}

void ChipletBridgeNet::RouteDeFT(const Router *r, const Flit *f, int in_channel,
                                 OutputSet *outputs, bool inject)
{
  // DeFT (Taheri et al., DATE'22; DFBM baseline): partitions each VN's VCs into
  // sub-VN0 (downward/source chiplet + interposer) and sub-VN1 (upward + dest chiplet),
  // while intra-chiplet traffic can use full VN VC pool.
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);
  int count = vn_hi - vn_lo + 1;
  assert(count >= 2);
  int mid = vn_lo + count / 2;
  int dn_lo = vn_lo, dn_hi = mid - 1;
  int up_lo = mid,   up_hi = vn_hi;

  int src_chip = net->NodeToChiplet(f->src);
  int dst_chip = net->NodeToChiplet(f->dest);

  if(inject) {
    if(src_chip == dst_chip) {
      outputs->AddRange(-1, vn_lo, vn_hi);
    } else {
      outputs->AddRange(-1, dn_lo, dn_hi);
    }
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      int lo = (src_chip == dst_chip) ? vn_lo : up_lo;
      int hi = (src_chip == dst_chip) ? vn_hi : up_hi;
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), lo, hi);
      } else {
        net->_RouteXYStep(r, cur, dst, false, lo, hi, outputs);
      }
    } else {
      int b_out = net->GetClosestBoundary(f->src);
      if(cur == b_out) {
        outputs->AddRange(net->GetBoundaryVPort(cur), dn_lo, dn_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, false, dn_lo, dn_hi, outputs);
      }
    }
  } else {
    if(f->dst_b < 0) {
      f->dst_b = net->GetOPICBoundary(dst);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      // Switch to sub-VN1 (upward) upon ascending into destination chiplet
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), up_lo, up_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, false, dn_lo, dn_hi, outputs);
    }
  }
}

void ChipletBridgeNet::RouteITB(const Router *r, const Flit *f, int in_channel,
                                OutputSet *outputs, bool inject)
{
  // Same routing oblivious paths as RC; boundary router uses BRIDGE_ITB eject/drop/reinject
  RouteRC(r, f, in_channel, outputs, inject);
}

void ChipletBridgeNet::RouteRC(const Router *r, const Flit *f, int in_channel,
                               OutputSet *outputs, bool inject)
{
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);

  if(inject) {
    outputs->AddRange(-1, vn_lo, vn_hi);
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;
  int dst_chip = net->NodeToChiplet(dst);
  bool adapt = net->IsRCAdaptive();

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), vn_lo, vn_hi);
      } else {
        net->_RouteXYStep(r, cur, dst, adapt, vn_lo, vn_hi, outputs);
      }
    } else {
      int b_out = net->GetOPICBoundary(f->src);
      if(cur == b_out) {
        int iv_lo, iv_hi;
        GetVNRange(net, f, true, iv_lo, iv_hi);
        outputs->AddRange(net->GetBoundaryVPort(cur), iv_lo, iv_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, adapt, vn_lo, vn_hi, outputs);
      }
    }
  } else {
    int iv_lo, iv_hi;
    GetVNRange(net, f, true, iv_lo, iv_hi);
    if(f->dst_b < 0) {
      // Distribute inbound packets evenly across destination chiplet's boundaries (RC Sec. 6.1.1)
      f->dst_b = net->GetOPICBoundary(dst);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), vn_lo, vn_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, adapt, iv_lo, iv_hi, outputs);
    }
  }
}

void ChipletBridgeNet::RouteDFBM(const Router *r, const Flit *f, int in_channel,
                                 OutputSet *outputs, bool inject)
{
  // DFBM: zero intra-chiplet modification; unconstrained full VC pool per VN;
  // boundary router runs Bypass + CVN-DB, interposer runs CM Rule 3 inbound gating.
  ChipletBridgeNet *net = _instance;
  assert(net);
  outputs->Clear();

  int vn_lo, vn_hi;
  GetVNRange(net, f, false, vn_lo, vn_hi);

  if(inject) {
    outputs->AddRange(-1, vn_lo, vn_hi);
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;
  int dst_chip = net->NodeToChiplet(dst);

  if(!net->IsInterposerRouter(cur)) {
    int cur_chip = net->NodeToChiplet(cur);
    if(cur_chip == dst_chip) {
      if(cur == dst) {
        outputs->AddRange(net->GetLocalPort(cur), vn_lo, vn_hi);
      } else {
        net->_RouteXYStep(r, cur, dst, false, vn_lo, vn_hi, outputs);
      }
    } else {
      int b_out = net->GetClosestBoundary(f->src);
      if(cur == b_out) {
        int iv_lo, iv_hi;
        GetVNRange(net, f, true, iv_lo, iv_hi);
        outputs->AddRange(net->GetBoundaryVPort(cur), iv_lo, iv_hi);
      } else {
        net->_RouteXYStep(r, cur, b_out, false, vn_lo, vn_hi, outputs);
      }
    }
  } else {
    int iv_lo, iv_hi;
    GetVNRange(net, f, true, iv_lo, iv_hi);
    if(f->dst_b < 0) {
      f->dst_b = net->GetOPICBoundary(dst);
    }
    int target_ir = net->GetInterposerForBoundary(f->dst_b);
    if(cur == target_ir) {
      outputs->AddRange(net->GetInterposerUpPort(cur, f->dst_b), vn_lo, vn_hi);
    } else {
      net->_RouteXYStep(r, cur, target_ir, false, iv_lo, iv_hi, outputs);
    }
  }
}

#ifndef _CHIPLET_RECOVERY_HPP_
#define _CHIPLET_RECOVERY_HPP_

#include <string>
#include <vector>
#include <map>
#include "network.hpp"
#include "routefunc.hpp"

class ChipletRecoveryNet : public Network {
public:
  enum TopoMode {
    ACTIVE_INTERPOSER_4X4 = 0, // Steered Bubble (TACO 2025): 4x(4x4) chiplets + 4x4 active interposer
    IPDR_2C_MESH_RING,         // IPDR (TVLSI 2025) Topo 1: 2x(4x4) chiplets, 2 D2D links
    IPDR_4C_MESH_MESH,         // IPDR (TVLSI 2025) Topo 2: 4x(4x4) chiplets, 8 D2D links
    IPDR_4C_RING_MESH          // IPDR (TVLSI 2025) Topo 3: 4x(8-ring) chiplets, 8 D2D links
  };

  struct RouterInfo {
    int id;
    int chiplet_id;      // -1 for interposer
    bool is_interposer;
    bool is_boundary;
    bool is_root;
    int root_chiplet_id; // for interposer router
    int x, y;            // local coords (or ring index in x)
    int cx, cy;          // chiplet grid coords
    int num_ports;
    int local_port;      // -1 if no local node
    // port -> (peer_router, is_v_up, is_v_down, is_d2d, peer_chiplet)
    vector<int> port_peer;
    vector<bool> port_is_d2d;
    vector<bool> port_is_vup;
    vector<bool> port_is_vdown;
    vector<bool> port_faulty;
    vector<int> port_peer_chiplet;
  };

private:
  TopoMode _mode;
  int _num_chiplets;
  int _chiplet_size;
  int _chiplet_k;
  int _nop_latency;
  int _nop_bw_scale;
  int _link_faults;
  int _fault_seed;
  bool _packet_packing;

  vector<RouterInfo> _rinfo;
  // For each chiplet: list of boundary router IDs
  vector<vector<int> > _chiplet_boundaries;

  virtual void _ComputeSize(const Configuration &config);
  virtual void _BuildNet(const Configuration &config);
  void _AddBidirectionalLink(int u, int port_u, int v, int port_v,
                             int &chan_idx, int latency,
                             bool u_to_v_vup, bool u_to_v_vdown, bool is_d2d);

public:
  ChipletRecoveryNet(const Configuration &config, const string &name);
  virtual ~ChipletRecoveryNet() {}

  static void RegisterRoutingFunctions();

  TopoMode GetMode() const { return _mode; }
  const RouterInfo &GetRouterInfo(int r) const { return _rinfo[r]; }
  const vector<int> &GetChipletBoundaries(int cid) const { return _chiplet_boundaries[cid]; }
  int GetNumChiplets() const { return _num_chiplets; }
  int GetChipletK() const { return _chiplet_k; }
  int GetChipletSize() const { return _chiplet_size; }
  bool IsPacketPacking() const { return _packet_packing; }
  int GetNoPBwScale() const { return _nop_bw_scale; }

  // Helper to select best healthy boundary router in cur_chiplet towards dst_chiplet
  int SelectBoundaryRouter(int cur_r, int dst_chiplet, bool avoid_faults, bool congestion_aware) const;
  int NextHopIntraChiplet(int cur_r, int target_r) const;
  int NextHopInterposer(int cur_r, int target_interposer_r) const;
  int InterposerRouterForBoundary(int bound_r) const;
  int FindD2DPortToChiplet(int bound_r, int next_chiplet) const;
  int NextChipletXY(int cur_cid, int dst_cid) const;
};

extern ChipletRecoveryNet *gChipletRecoveryNet;

#endif

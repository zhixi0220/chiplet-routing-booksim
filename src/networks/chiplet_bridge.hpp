#ifndef _CHIPLET_BRIDGE_HPP_
#define _CHIPLET_BRIDGE_HPP_

#include <vector>
#include <deque>
#include <map>
#include <set>
#include <string>
#include <utility>

#include "network.hpp"
#include "routefunc.hpp"
#include "flit.hpp"

class IQRouter;

enum BridgeMode {
  BRIDGE_NONE = 0,
  BRIDGE_RC   = 1,
  BRIDGE_ITB  = 2,
  BRIDGE_DFBM = 3
};

struct ChipletDesc {
  int id;
  int w;
  int h;
  int base_node;
  int num_nodes;
  bool is_cpu;
  vector<int> boundaries;      // global router IDs of boundary routers in this chiplet
  vector<int> interp_targets;  // corresponding interposer router IDs
};

struct OPICRequest {
  int arrive_time;
  int src_node;
  int pid;
  int cl;
  int vn;
};

struct ITBRetransmitItem {
  int ready_time;
  int src_node;
  int cl;
  vector<Flit *> flits;
};

class ChipletBridgeNet : public Network {
public:
  ChipletBridgeNet(const Configuration &config, const string &name);
  virtual ~ChipletBridgeNet();

  static void RegisterRoutingFunctions();
  static ChipletBridgeNet *Instance() { return _instance; }

  // Topology queries
  int NumChiplets() const { return (int)_chiplets.size(); }
  int NumVNs() const { return _num_vns; }
  int NumVCsPerVN() const { return _vcs_per_vn; }
  int ChipletVCs() const { return _chiplet_vcs; }
  int InterposerExtraVCs() const { return _interposer_extra_vcs; }
  BridgeMode GetBridgeMode() const { return _bridge_mode; }
  int GetRCBufSize() const { return _rc_buf_size; }
  bool IsDFBMShared() const { return _dfbm_shared; }
  int GetDFBMCongThresh() const { return _dfbm_cong_thresh; }
  bool IsRCAdaptive() const { return _rc_adaptive; }
  bool IsCoherenceMode() const { return _coherence_mode; }

  int NodeToChiplet(int node) const;
  bool IsInterposerRouter(int rid) const { return rid >= _nodes; }
  bool IsBoundaryRouter(int rid) const { return rid >= 0 && rid < _nodes && _is_boundary[rid]; }
  int GetBoundaryVPort(int rid) const { return _boundary_vport[rid]; }
  int GetLocalPort(int rid) const { return _local_port[rid]; }
  int GetDirPort(int rid, int dir) const { return _dir_port[rid][dir]; } // 0=E,1=W,2=S,3=N
  int GetInterposerUpPort(int ir, int boundary_rid) const;
  int GetRouterX(int rid) const { return _rx[rid]; }
  int GetRouterY(int rid) const { return _ry[rid]; }
  int GetOPICBoundary(int node) const { return _opic_boundary[node]; }
  int GetOPICDepth(int node) const { return _opic_depth[node]; }
  int GetMTRBoundaryOut(int src) const;
  int GetMTRBoundaryIn(int dst, int src_interp_r) const;
  int GetClosestBoundary(int node) const { return _opic_boundary[node]; }
  int GetChipletDist(int a, int b) const;
  int GetInterposerForBoundary(int b_rid) const { return _boundary_to_interp[b_rid]; }
  int GetChipletClosestBoundaryToInterp(int dst_chip, int src_interp) const;
  int GetChipletBestBoundaryForDest(int dst_node, int src_interp) const;

  // Cycle-accurate Bridge / OPIC / ITB / DFBM callbacks
  void StepBridgeControllers(int cur_time);

  // RC OPIC injection control (called from TrafficManager)
  bool CanInjectPacket(int src_node, Flit *head, int cur_time);
  void OnPacketInjected(int src_node, Flit *head, int cur_time);

  // Called by IQRouter when outbound packet enters/exits boundary bridge buffer
  bool CanAdmitDFBMBuffer(int b_rid, int vn, int used_total, const vector<int> &used_vn) const;
  bool CanAdmitDFBMInbound(int b_rid, const Flit *f) const;
  void OnDFBMInboundAdmitted(int b_rid, Flit *f);
  void OnOutboundEnterBridge(int b_rid, const Flit *f, bool bypassed = false);
  void OnOutboundExitBridge(int b_rid, const Flit *f);
  void OnPacketRetired(const Flit *head, int cur_time);
  void ReleaseDummyCredit(int chip_node);

  // ITB drop/retransmit interface
  bool TryReserveITB(int b_rid);
  void OnITBDropFlit(int b_rid, Flit *f, int cur_time);
  bool HasITBRetransmit(int src_node, int cur_time) const;
  ITBRetransmitItem PopITBRetransmit(int src_node);

  // Dummy packet & coherence tracking (DFBM Fig. 17)
  void RecordDummyPacket() { ++_dummy_packets; }
  void RecordNormalPacket() { ++_normal_packets; }
  void RecordBridgeAccess() { ++_bridge_buf_accesses; }
  void RecordITBAck(int hops) { ++_itb_acks; _itb_ctrl_hops += hops; }

  // Reporting
  void DisplayBridgeStats(ostream &os, int total_cycles) const;
  void ResetBridgeStats();

  // Routing functions
  static void RouteNaiveXY(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteMTR(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteVCSep(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteDeFT(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteITB(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteRC(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);
  static void RouteDFBM(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject);

private:
  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);
  void _SetupArchitecture(const string &arch);
  void _BuildOPICTrees();
  void _SolveMTRForAllChiplets();
  void _SolveMTRForChiplet(const ChipletDesc &chip);
  void _RouteXYStep(const Router *r, int cur_rid, int target_rid, bool adaptive,
                    int vc_lo, int vc_hi, OutputSet *outputs) const;

  static ChipletBridgeNet *_instance;

  string _arch;
  BridgeMode _bridge_mode;
  int _rc_buf_size;          // 0 = infinite
  bool _opic_enabled;
  bool _rc_adaptive;
  int _interposer_extra_vcs;
  int _interposer_latency;
  int _vertical_latency;
  int _num_vns;
  int _total_vcs;
  int _vcs_per_vn;
  int _chiplet_vcs;
  bool _dfbm_shared;
  int _dfbm_cong_thresh;
  int _dfbm_prealloc_credits;
  bool _coherence_mode;

  bool _report_router_residency;
  bool _report_link_util;
  bool _report_hop_energy;

  vector<ChipletDesc> _chiplets;
  int _interposer_w;
  int _interposer_h;
  int _interposer_base;

  // Per-router geometry & ports
  vector<int> _node_chip;
  vector<int> _rx, _ry;
  vector<bool> _is_boundary;
  vector<int> _boundary_to_interp;
  vector<int> _local_port;
  vector<int> _boundary_vport;
  vector<vector<int> > _dir_port; // [rid][4]: E,W,S,N
  vector<map<int, int> > _interp_up_port; // [ir][b_rid] -> out_port

  // OPIC tree state (per chiplet node -> boundary)
  vector<int> _opic_boundary;
  vector<int> _opic_depth;

  // MTR per-chiplet legal boundary tables (exact composable CDG-acyclic)
  // _mtr_out_boundary[node] = closest legal outbound boundary router
  // _mtr_in_boundaries[node] = list of legal inbound boundary routers for node
  vector<int> _mtr_out_boundary;
  vector<vector<int> > _mtr_in_boundaries;
  int _mtr_prohibited_turns;

  // RC OPIC runtime state: per boundary router & VN
  map<pair<int, int>, int> _rc_granted; // (b_rid, vn) -> currently granted count
  map<pair<int, int>, deque<OPICRequest> > _opic_pending; // (b_rid, vn) -> waiting REQs
  map<int, int> _opic_grant_ready_time; // pid -> cycle permission arrives at source
  set<int> _opic_req_sent;              // pids that already issued REQ

  // DFBM CM runtime state: per chiplet (centralized DFBM gateway, Fig. 1 & Fig. 4)
  vector<int> _dfbm_prealloc_avail;          // [chip_id] -> available pre-allocated credits (Out-Req)
  vector<int> _dfbm_reserved_passive;        // [chip_id] -> credits reserved for passive responses
  vector<int> _dfbm_chip_cvndb_used;         // [chip_id] -> total CVN-DB slots occupied across chiplet boundaries
  map<int, vector<int> > _dfbm_inflight_vn;  // b_rid -> [vn0, vn1, vn2] in-flight expected toward DFBM
  map<int, int> _dfbm_cvndb_used_total;      // b_rid -> total slots occupied in CVN-DB
  map<int, vector<int> > _dfbm_cvndb_used_vn;// b_rid -> per-VN occupied in CVN-DB

  // ITB runtime state
  map<int, int> _itb_used;
  map<int, vector<Flit *> > _itb_dropping; // pid -> collected flits until tail
  map<int, deque<ITBRetransmitItem> > _itb_retransmit_q; // src_node -> ready packets

  // Telemetry counters
  long long _opic_msgs;
  long long _itb_acks;
  long long _itb_nacks;
  long long _itb_drops;
  long long _itb_ctrl_hops;
  long long _bridge_buf_accesses;
  long long _dummy_packets;
  long long _normal_packets;
  long long _dfbm_bypass_pkts;
  long long _dfbm_buffered_pkts;
  long long _dfbm_cm_blocks;
};

#endif

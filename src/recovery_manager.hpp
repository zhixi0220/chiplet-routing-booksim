#ifndef _RECOVERY_MANAGER_HPP_
#define _RECOVERY_MANAGER_HPP_

#include <string>
#include <vector>
#include <map>
#include <set>
#include <deque>
#include <iostream>

#include "config_utils.hpp"
#include "flit.hpp"

class Network;
class IQRouter;
class BufferState;

struct PortLinkInfo {
  int peer_router;
  int peer_in_port;   // for an out_port: peer's input port
  int peer_out_port;  // for an in_port: peer's output port
  bool is_local;      // injection/ejection port
  bool is_faulty;
  bool is_vertical_up;    // interposer -> chiplet
  bool is_vertical_down;  // chiplet -> interposer
  bool is_d2d;            // chiplet <-> chiplet NoP link
};

class RecoveryManager {
public:
  enum Scheme {
    NONE = 0,
    DISHA,
    SPIN,
    SWAP,
    DRAIN,
    STEERED_BUBBLE,
    UPP,
    IPDR
  };

  struct ChipletMeta {
    int router_chiplet_id; // -1 for interposer router
    bool is_interposer;
    bool is_boundary;
    bool is_root;
    int root_chiplet_id;   // for interposer router: which chiplet it belongs to
    int x, y;              // local coordinates inside chiplet or interposer
  };

private:
  Network *_net;
  Scheme _scheme;
  int _num_routers;
  int _vcs;
  int _vc_buf_size;

  // Config params
  int _timeout;
  int _disha_max_misroutes;
  int _swap_duty_cycle;
  int _swap_max_pkt_size;
  int _drain_epoch;
  int _drain_predrain_window;
  int _sb_time_slice;
  int _sb_vnets;
  bool _dump_stats;

  // Topology adjacency discovered from Network channels
  vector<vector<PortLinkInfo> > _out_links; // [r][out_port]
  vector<vector<PortLinkInfo> > _in_links;  // [r][in_port]
  vector<ChipletMeta> _chiplet_meta;

  // ---- DISHA state ----
  int _disha_token_pid;
  int _disha_rr_cursor;
  long long _disha_token_seizures;
  long long _disha_recovered_pkts;

  // ---- SPIN state ----
  int _spin_epoch;
  vector<int> _spin_last_probe_time;
  long long _spin_count;
  long long _spin_probes;
  long long _spin_probe_hops;
  long long _spin_move_hops;
  long long _spin_kill_moves;
  long long _spin_false_positives;
  long long _spin_sm_link_cycles;
  long long _spin_pkts_moved;

  // ---- SWAP state ----
  vector<int> _swap_ptr_in;
  vector<int> _swap_ptr_vc;
  long long _swap_initiated;
  long long _swap_succeeded;
  long long _swap_link_flits;

  // ---- DRAIN state ----
  // drain_turn_table[r][in_port] = out_port
  vector<vector<int> > _drain_turn_table;
  long long _drain_windows;
  long long _drain_pkts_moved;

  // ---- Steered Bubble & UPP state ----
  vector<int> _sb_up_timeslice;
  vector<int> _sb_down_timeslice;
  vector<int> _sb_last_tout_time;
  vector<int> _sb_last_ict_time;
  vector<long long> _sb_tout_map;
  vector<long long> _sb_ict_map;
  vector<long long> _sb_updown_map;
  long long _sb_tout_detections;
  long long _sb_ict_detections;
  long long _sb_updown_detections;
  long long _sb_recoveries;
  long long _sb_redirects;

  // ---- IPDR state ----
  enum IPDRState { IPDR_IDLE = 0, IPDR_DD, IPDR_RECOVERY };
  vector<IPDRState> _ipdr_state;
  vector<int> _ipdr_trigger_time;  // scheduled cycle to enter s_recovery
  vector<int> _ipdr_finish_time;   // scheduled cycle to exit s_recovery
  vector<int> _ipdr_prio_pid;      // per-chiplet active prioritized packet id
  long long _ipdr_triggers;
  long long _ipdr_recovery_cycles;

  // Internal helpers
  void _BuildAdjacency();
  void _BuildDrainCycle();
  IQRouter *_GetIQ(int r) const;

  bool _CanTransferPacket(int r, int in_port, int vc) const;
  bool _AtomicRingShift(const vector<int> &routers,
                        const vector<int> &in_ports,
                        const vector<int> &vcs,
                        int freeze_cycles);
  bool _AtomicSwapPair(int r1, int in1, int vc1,
                       int r2, int in2, int vc2,
                       int freeze_cycles);
  void _AdjustUpstreamBufferState(int r, int in_port, int vc, int delta, int new_pid, bool mark_occupied);

  void _StepDISHA(int sim_time);
  void _StepSPIN(int sim_time);
  void _StepSWAP(int sim_time);
  void _StepDRAIN(int sim_time);
  void _StepSteeredBubble(int sim_time);
  void _StepUPP(int sim_time);
  void _StepIPDR(int sim_time);

public:
  RecoveryManager(Network *net, const Configuration &config);
  ~RecoveryManager() {}

  void Init();
  void SetChipletMeta(int r, const ChipletMeta &meta);
  void MarkPortType(int r, int out_port, bool v_up, bool v_down, bool is_d2d);
  void MarkLinkFaulty(int r, int out_port);

  void Evaluate();
  void OnFlitEjected(const Flit *f, int router_id);

  Scheme GetScheme() const { return _scheme; }
  int GetHiddenRecoveryVC() const;
  bool IsRouterInIPDRRecovery(int r) const;
  bool CheckIPDRVCAllowed(int r, int in_vc, int out_vc, const Flit *f) const;
  int GetDishaMaxMisroutes() const { return _disha_max_misroutes; }
  bool IsDRAINPreDrain(int sim_time) const;

  void PrintStats(ostream &os = cout) const;
};

#endif

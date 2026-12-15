#ifndef _PITSTOP_MESH_HPP_
#define _PITSTOP_MESH_HPP_

#include <vector>
#include <array>
#include <string>
#include "network.hpp"

// 2D Regular / Irregular (Faulty-Link) Mesh specifically supporting all algorithms
// and experiments from Pitstop (Farrokhbakht et al., HPCA 2021):
//   - EscapeVC (XY on fault-free / Up*-Down* spanning tree on faulty mesh + adaptive VCs)
//   - West-First (1-VC fault-free baseline, Fig. 18)
//   - Pitstop (0-VN rotating Root Router + 4 enabling conditions + NI-NI golden packet bypass)
//   - SPIN (128-cycle timeout detection + global sync probe/move recovery)
//   - SWAP (duty=1 adjacent-packet misrouting / weaving)
//   - DRAIN (periodic network draining)
class PitstopMesh : public Network {
public:
  enum Dir {
    DIR_E = 0,
    DIR_W = 1,
    DIR_S = 2,
    DIR_N = 3,
    DIR_LOCAL = 4,
    NUM_DIRS = 5
  };

  enum Scheme {
    SCHEME_NONE = 0,
    SCHEME_PITSTOP = 1,
    SCHEME_SPIN = 2,
    SCHEME_SWAP = 3,
    SCHEME_DRAIN = 4
  };

private:
  int _k; // mesh side (4 for 4x4, 8 for 8x8)
  Scheme _scheme;
  int _user_vcs;         // normal inter-router VCs visible to non-bypass packets
  int _num_msg_classes;  // 1 for synthetic 0-VN, 6 for MOESI-Hammer proxy
  int _spin_threshold;   // default 128 cycles
  int _swap_duty;        // default 1 cycle
  int _drain_period;     // default 2000 (or 64000)
  int _nic_total_vcs;    // Pitstop Fig. 14 shared NI buffer (0=disabled, 2/4/6/8)

  std::vector<std::array<int, NUM_DIRS> > _dir_to_port;
  std::vector<std::vector<int> > _port_to_dir;
  std::vector<std::array<int, NUM_DIRS> > _nbr_router;
  std::vector<std::array<bool, 4> > _link_faulty;

  // Offline all-pairs shortest-path distances on the healthy link graph (Pitstop Table II)
  std::vector<std::vector<int> > _sp_dist;
  // Up*/Down* BFS spanning-tree rank for EscapeVC on irregular topologies
  std::vector<int> _updown_rank;
  bool _has_faults;

  // Contiguous Hamiltonian tour of all k*k routers for Pitstop Root Router rotation
  std::vector<int> _root_tour;
  std::vector<int> _tour_pos; // router -> index in tour

  // Pitstop per-message-class state:
  mutable std::vector<int> _root_idx;          // current index in _root_tour per msg_class
  mutable std::vector<int> _active_golden_pid; // PID of active golden packet per msg_class (-1 if Done)
  mutable std::vector<int> _golden_start_time; // timestamp when golden packet entered bypass
  mutable int _last_tour_cycle;

  // SPIN / SWAP / DRAIN runtime state & telemetry
  mutable std::vector<int> _spin_active_pid;   // global SPIN sync lock (-1 if idle)
  mutable int _spin_unlock_time;
  mutable long long _golden_packet_count;
  mutable long long _total_routed_packets;
  mutable long long _swap_misroute_count;
  mutable long long _spin_trigger_count;
  mutable long long _drain_trigger_count;

  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);
  void _ParseFaultLinks(const Configuration &config);
  void _PrecomputeShortestPathsAndUpDown();
  void _BuildRootTour();

public:
  PitstopMesh(const Configuration &config, const std::string &name);
  virtual ~PitstopMesh();
  static void RegisterRoutingFunctions();

  static PitstopMesh *gInstance;

  inline int K() const { return _k; }
  inline Scheme GetScheme() const { return _scheme; }
  inline int UserVCs() const { return _user_vcs; }
  inline int NumMsgClasses() const { return _num_msg_classes; }
  inline int SpinThreshold() const { return _spin_threshold; }
  inline int SwapDuty() const { return _swap_duty; }
  inline int DrainPeriod() const { return _drain_period; }
  inline int NicTotalVCs() const { return _nic_total_vcs; }
  inline bool HasFaults() const { return _has_faults; }

  inline int DirToPort(int r, int dir) const { return _dir_to_port[r][dir]; }
  inline int PortToDir(int r, int port) const {
    if (port < 0 || port >= (int)_port_to_dir[r].size()) return -1;
    return _port_to_dir[r][port];
  }
  inline int Nbr(int r, int dir) const { return _nbr_router[r][dir]; }
  inline bool IsLinkFaulty(int r, int dir) const {
    if (dir < 0 || dir >= 4) return false;
    return _link_faulty[r][dir];
  }
  inline int SPDist(int u, int v) const { return _sp_dist[u][v]; }
  inline int UpDownRank(int r) const { return _updown_rank[r]; }

  // Pitstop Root rotation & golden packet helpers
  void AdvanceRootRouters(int sim_time) const;
  bool IsRootRouter(int r, int mclass) const;
  bool TryPromoteGolden(int r, int mclass, int pid, int sim_time) const;
  void ReleaseGolden(int mclass, int pid) const;
  bool IsActiveGolden(int mclass, int pid) const;

  // SPIN / SWAP / DRAIN helpers
  bool TryTriggerSpin(int pid, int sim_time, int wait_cycles) const;
  void ReleaseSpin(int pid) const;
  void RecordRoutedPacket() const { ++_total_routed_packets; }
  void RecordSwapMisroute() const { ++_swap_misroute_count; }
  void RecordDrainTrigger() const { ++_drain_trigger_count; }
  void PrintTelemetry() const;
};

#endif

#ifndef _CHIPLET_25D_HPP_
#define _CHIPLET_25D_HPP_

#include <vector>
#include <string>
#include <array>
#include "network.hpp"

class Chiplet25D : public Network {
public:
  enum Dir {
    DIR_E = 0,
    DIR_W = 1,
    DIR_S = 2,
    DIR_N = 3,
    DIR_VERT = 4,
    DIR_LOCAL = 5,
    NUM_DIRS = 6
  };

private:
  int _cx; // chiplets in X
  int _cy; // chiplets in Y
  int _m;  // mesh side per chiplet (4 -> 4x4)
  int _num_chiplets;
  int _ix; // interposer X = 2 * _cx
  int _iy; // interposer Y = 2 * _cy
  int _chip_routers;
  int _int_routers;

  int _vl_latency;
  int _hl_chip_latency;
  int _hl_int_latency;
  int _rc_boundary_delay;
  bool _enable_spare_vl;
  std::string _vl_layout;

  // Per-chiplet 4 boundary local router IDs (0..M*M-1)
  std::array<int, 4> _bndry_local;
  // Local ID -> boundary slot (0..3) or -1
  std::vector<int> _local_to_bndry;
  // Spare VL index per boundary slot (0..3)
  std::array<int, 4> _spare_bndry;

  // Port mapping: _dir_to_port[r][dir] -> port index (-1 if absent)
  std::vector<std::array<int, NUM_DIRS> > _dir_to_port;
  std::vector<std::vector<int> > _port_to_dir;
  std::vector<std::array<int, NUM_DIRS> > _nbr_router;

  // Fault masks
  // _down_vl_fault[c] bit b (0..3) = 1 if Down VL (chiplet c slot b -> interposer) is faulty
  // _up_vl_fault[c]   bit b (0..3) = 1 if Up VL (interposer -> chiplet c slot b) is faulty
  std::vector<int> _down_vl_fault;
  std::vector<int> _up_vl_fault;

  // Precomputed Algorithm 2 optimal VL assignment table:
  // _opt_vl_lut[healthy_mask (1..15)][local_id (0..15)] -> chosen boundary slot (0..3)
  std::vector<std::vector<int> > _opt_vl_lut;
  // Distance-based VL assignment table:
  std::vector<std::vector<int> > _dis_vl_lut;

  // MTR permitted boundary slots per chiplet & direction (computed deadlock-free)
  // _mtr_down_slots[c], _mtr_up_slots[c]
  std::vector<std::vector<int> > _mtr_down_slots;
  std::vector<std::vector<int> > _mtr_up_slots;

  // Per-router round-robin VN counter for Algorithm 1
  mutable std::vector<int> _rr_vn_cnt;

  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);
  void _ParseFaults(const Configuration &config);
  void _PrecomputeVLLUTs();
  void _InitMTRPermittedSlots();

public:
  Chiplet25D(const Configuration &config, const std::string &name);
  virtual ~Chiplet25D();
  static void RegisterRoutingFunctions();

  static Chiplet25D *gInstance;

  // Coordinate helpers
  inline int Cx() const { return _cx; }
  inline int Cy() const { return _cy; }
  inline int M() const { return _m; }
  inline int NumChiplets() const { return _num_chiplets; }
  inline int Ix() const { return _ix; }
  inline int Iy() const { return _iy; }
  inline int ChipRouters() const { return _chip_routers; }
  inline bool IsInterposer(int r) const { return r >= _chip_routers; }
  inline int RouterChiplet(int r) const { return r / (_m * _m); }
  inline int RouterLocal(int r) const { return r % (_m * _m); }
  inline int BoundarySlot(int local_id) const { return _local_to_bndry[local_id]; }
  inline int BoundaryLocalID(int slot) const { return _bndry_local[slot]; }
  inline int SpareSlot(int slot) const { return _spare_bndry[slot]; }
  inline bool EnableSpareVL() const { return _enable_spare_vl; }

  int ChipletRouterID(int chip, int lx, int ly) const;
  int InterposerRouterID(int ix, int iy) const;
  int BoundaryRouterID(int chip, int slot) const;
  int BoundaryInterposerID(int chip, int slot) const;
  void InterposerCoords(int r, int &ix, int &iy) const;
  void InterposerOwner(int r, int &chip, int &slot) const;

  inline int DirToPort(int r, int dir) const { return _dir_to_port[r][dir]; }
  inline int PortToDir(int r, int port) const {
    if (port < 0 || port >= (int)_port_to_dir[r].size()) return -1;
    return _port_to_dir[r][port];
  }

  inline int DownHealthyMask(int chip) const { return (~_down_vl_fault[chip]) & 0xF; }
  inline int UpHealthyMask(int chip) const { return (~_up_vl_fault[chip]) & 0xF; }
  inline bool IsDownVLFaulty(int chip, int slot) const { return (_down_vl_fault[chip] >> slot) & 1; }
  inline bool IsUpVLFaulty(int chip, int slot) const { return (_up_vl_fault[chip] >> slot) & 1; }

  int SelectOptimalVL(int healthy_mask, int local_id) const;
  int SelectDistanceVL(int healthy_mask, int local_id) const;
  int SelectRandomVL(int healthy_mask) const;
  int SelectMTRDownSlot(int chip, int local_id) const;
  int SelectMTRUpSlot(int chip, int local_id) const;
  int NextRRVN(int r) const;
};

#endif

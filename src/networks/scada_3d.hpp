#ifndef _SCADA_3D_HPP_
#define _SCADA_3D_HPP_

#include <vector>
#include <array>
#include <string>
#include "network.hpp"

class Scada3D : public Network {
public:
  enum Dir {
    DIR_E = 0,     // +x / +X
    DIR_W = 1,     // -x / -X
    DIR_S = 2,     // +y / +Y
    DIR_N = 3,     // -y / -Y
    DIR_UP = 4,    // +z / +Z
    DIR_DOWN = 5,  // -z / -Z
    DIR_LOCAL = 6, // PE
    NUM_DIRS = 7
  };

private:
  int _lx, _ly, _lz; // chiplet grid dimensions (4, 6, 8)
  int _m;            // cores per chiplet side (4, 6, 8)
  int _tsv_m, _tsv_n;
  int _tsv_latency;
  int _d2d_latency;

  std::vector<std::array<int, NUM_DIRS> > _dir_to_port;
  std::vector<std::vector<int> > _port_to_dir;
  std::vector<std::array<int, NUM_DIRS> > _nbr_router;

  void _ComputeSize(const Configuration &config);
  void _BuildNet(const Configuration &config);

public:
  Scada3D(const Configuration &config, const std::string &name);
  virtual ~Scada3D();
  static void RegisterRoutingFunctions();

  static Scada3D *gInstance;

  inline int Lx() const { return _lx; }
  inline int Ly() const { return _ly; }
  inline int Lz() const { return _lz; }
  inline int M()  const { return _m; }
  inline int TsvM() const { return _tsv_m; }
  inline int TsvN() const { return _tsv_n; }

  inline int RouterID(int X, int Y, int Z, int m, int n) const {
    return ((Z * _ly + Y) * _lx + X) * (_m * _m) + n * _m + m;
  }

  inline void Coords(int r, int &X, int &Y, int &Z, int &m, int &n) const {
    int npc = _m * _m;
    int chip = r / npc;
    int loc = r % npc;
    m = loc % _m;
    n = loc / _m;
    X = chip % _lx;
    Y = (chip / _lx) % _ly;
    Z = chip / (_lx * _ly);
  }

  inline bool IsTsvRouter(int m, int n) const {
    return (m == _tsv_m && n == _tsv_n);
  }

  inline int DirToPort(int r, int dir) const { return _dir_to_port[r][dir]; }
  inline int PortToDir(int r, int port) const {
    if (port < 0 || port >= (int)_port_to_dir[r].size()) return -1;
    return _port_to_dir[r][port];
  }

  // Query real-time sum of vertical link queue occupancies along chiplet column (X, Y)
  // from plane z_start to plane z_end (ScaDA-Rou Sec. II.B!)
  int VerticalPathQueueLoad(int X, int Y, int z_start, int z_end) const;
};

#endif

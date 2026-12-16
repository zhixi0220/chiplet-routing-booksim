#include "recovery_routing.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <queue>
#include <set>

#include "booksim.hpp"
#include "network.hpp"
#include "routefunc.hpp"
#include "random_utils.hpp"
#include "globals.hpp"
#include "routers/iq_router.hpp"
#include "networks/dragonfly.hpp"

bool gMeshHasFaults = false;
int gMeshFaultK = 0;
vector<vector<vector<int> > > gMeshShortestPorts;
vector<vector<int> > gMeshUpDownPort;
static int gDishaMaxMisroutes = 0;

// 2D Mesh port mapping in KNCube:
// port 0 = +X (East), port 1 = -X (West), port 2 = +Y (South), port 3 = -Y (North), port 4 = Local
static inline int mesh_neighbor(int r, int p, int k)
{
  int x = r % k;
  int y = r / k;
  if (p == 0) return (x + 1 < k) ? (r + 1) : -1;
  if (p == 1) return (x - 1 >= 0) ? (r - 1) : -1;
  if (p == 2) return (y + 1 < k) ? (r + k) : -1;
  if (p == 3) return (y - 1 >= 0) ? (r - k) : -1;
  return -1;
}

static bool is_mesh_connected(int k, const vector<vector<bool> > &faulty)
{
  int N = k * k;
  vector<bool> vis(N, false);
  queue<int> q;
  vis[0] = true;
  q.push(0);
  int cnt = 1;
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (int p = 0; p < 4; ++p) {
      if (faulty[u][p]) continue;
      int v = mesh_neighbor(u, p, k);
      if (v >= 0 && !vis[v]) {
        vis[v] = true;
        q.push(v);
        ++cnt;
      }
    }
  }
  return cnt == N;
}

void BuildFaultyMeshTables(Network *net, int k, int num_faults, int seed)
{
  gMeshHasFaults = false;
  gMeshFaultK = k;
  int N = k * k;
  vector<vector<bool> > faulty(N, vector<bool>(4, false));

  // Mark boundary wraparound ports as non-existent for mesh
  for (int r = 0; r < N; ++r) {
    for (int p = 0; p < 4; ++p) {
      if (mesh_neighbor(r, p, k) < 0) faulty[r][p] = true;
    }
  }

  if (num_faults > 0) {
    // Collect all undirected interior mesh edges
    vector<pair<int, int> > edges; // (u, port_u) where port_u in {0 (+X), 2 (+Y)}
    for (int r = 0; r < N; ++r) {
      if (mesh_neighbor(r, 0, k) >= 0) edges.push_back(make_pair(r, 0));
      if (mesh_neighbor(r, 2, k) >= 0) edges.push_back(make_pair(r, 2));
    }
    // Deterministic shuffle using seed
    unsigned int st = (unsigned int)(seed * 2654435761u + 12345u);
    for (int i = (int)edges.size() - 1; i > 0; --i) {
      st = st * 1103515245u + 12345u;
      int j = (st >> 16) % (i + 1);
      swap(edges[i], edges[j]);
    }

    int applied = 0;
    for (size_t i = 0; i < edges.size() && applied < num_faults; ++i) {
      int u = edges[i].first;
      int pu = edges[i].second;
      int v = mesh_neighbor(u, pu, k);
      int pv = (pu == 0) ? 1 : 3;
      faulty[u][pu] = true;
      faulty[v][pv] = true;
      if (is_mesh_connected(k, faulty)) {
        net->OutChannelFault(u, pu, true);
        net->OutChannelFault(v, pv, true);
        ++applied;
      } else {
        faulty[u][pu] = false;
        faulty[v][pv] = false;
      }
    }
    gMeshHasFaults = (applied > 0);
  }

  // 1. Precompute all-pairs fault-free shortest-path next-hop ports
  gMeshShortestPorts.assign(N, vector<vector<int> >(N));
  for (int dst = 0; dst < N; ++dst) {
    vector<int> dist(N, 1e9);
    queue<int> q;
    dist[dst] = 0;
    q.push(dst);
    while (!q.empty()) {
      int u = q.front();
      q.pop();
      for (int p = 0; p < 4; ++p) {
        if (faulty[u][p]) continue;
        int v = mesh_neighbor(u, p, k);
        if (v >= 0 && dist[v] > dist[u] + 1) {
          dist[v] = dist[u] + 1;
          q.push(v);
        }
      }
    }
    for (int u = 0; u < N; ++u) {
      if (u == dst) continue;
      for (int p = 0; p < 4; ++p) {
        if (faulty[u][p]) continue;
        int v = mesh_neighbor(u, p, k);
        if (v >= 0 && dist[v] == dist[u] - 1) {
          gMeshShortestPorts[u][dst].push_back(p);
        }
      }
    }
  }

  // 2. Precompute deadlock-free Up*/Down* routing table (BFS tree rooted at center node)
  int root = (k / 2) * k + (k / 2);
  vector<int> level(N, 1e9);
  queue<int> q;
  level[root] = 0;
  q.push(root);
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (int p = 0; p < 4; ++p) {
      if (faulty[u][p]) continue;
      int v = mesh_neighbor(u, p, k);
      if (v >= 0 && level[v] > level[u] + 1) {
        level[v] = level[u] + 1;
        q.push(v);
      }
    }
  }
  // Edge u -> v is UP iff (level[v] < level[u]) or (level[v] == level[u] && v < u); else DOWN.
  // Valid Up*/Down* path: 0+ UP hops followed by 0+ DOWN hops (never DOWN -> UP).
  // Compute shortest valid Up*/Down* next hop for every (src, dst) via 2-state BFS from dst!
  gMeshUpDownPort.assign(N, vector<int>(N, 0));
  for (int dst = 0; dst < N; ++dst) {
    // State 0: can still take DOWN edges (towards dst, i.e., backward from dst we follow DOWN edges in reverse)
    // State 1: already transitioned to UP phase (backward from dst we follow UP edges in reverse)
    vector<int> d_down(N, 1e9), d_up(N, 1e9);
    vector<int> p_down(N, -1), p_up(N, -1);
    queue<pair<int, int> > bq; // (node, phase: 0=down-only-to-dst, 1=up-then-down)
    d_down[dst] = 0;
    d_up[dst] = 0;
    bq.push(make_pair(dst, 0));
    bq.push(make_pair(dst, 1));
    while (!bq.empty()) {
      int v = bq.front().first;
      int ph = bq.front().second;
      bq.pop();
      int cur_d = (ph == 0) ? d_down[v] : d_up[v];
      for (int pv = 0; pv < 4; ++pv) {
        if (faulty[v][pv]) continue;
        int u = mesh_neighbor(v, pv, k);
        if (u < 0) continue;
        int pu = (pv == 0) ? 1 : (pv == 1 ? 0 : (pv == 2 ? 3 : 2));
        bool u_to_v_is_up = (level[v] < level[u]) || (level[v] == level[u] && v < u);
        if (ph == 0) {
          // v -> dst uses only DOWN edges; so u -> v can be DOWN (stays ph=0) or UP (enters ph=1)
          if (!u_to_v_is_up && d_down[u] > cur_d + 1) {
            d_down[u] = cur_d + 1;
            p_down[u] = pu;
            bq.push(make_pair(u, 0));
          }
          if (u_to_v_is_up && d_up[u] > cur_d + 1) {
            d_up[u] = cur_d + 1;
            p_up[u] = pu;
            bq.push(make_pair(u, 1));
          }
        } else {
          // ph == 1: v -> dst starts with an UP edge, so u -> v MUST also be UP
          if (u_to_v_is_up && d_up[u] > cur_d + 1) {
            d_up[u] = cur_d + 1;
            p_up[u] = pu;
            bq.push(make_pair(u, 1));
          }
        }
      }
    }
    for (int u = 0; u < N; ++u) {
      if (u == dst) {
        gMeshUpDownPort[u][dst] = 4;
      } else if (d_down[u] <= d_up[u] && p_down[u] >= 0) {
        gMeshUpDownPort[u][dst] = p_down[u];
      } else if (p_up[u] >= 0) {
        gMeshUpDownPort[u][dst] = p_up[u];
      } else {
        gMeshUpDownPort[u][dst] = p_down[u] >= 0 ? p_down[u] : 0;
      }
    }
  }
}

// ============================================================================
// DISHA (ISCA 1995) & Torus Baselines on 2D Torus
// ============================================================================

static void torus_min_ports(int cur, int dst, int k, vector<int> &ports)
{
  ports.clear();
  int cx = cur % k, cy = cur / k;
  int dx = dst % k, dy = dst / k;
  if (cx != dx) {
    int east = (dx - cx + k) % k;
    int west = (cx - dx + k) % k;
    if (east <= west) ports.push_back(0);
    if (west <= east) ports.push_back(1);
  }
  if (cy != dy) {
    int south = (dy - cy + k) % k;
    int north = (cy - dy + k) % k;
    if (south <= north) ports.push_back(2);
    if (north <= south) ports.push_back(3);
  }
}

void disha_torus(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  outputs->Clear();
  int db_vc = gNumVCs - 1;
  int norm_end = max(0, db_vc - 1);

  if (inject) {
    outputs->AddRange(-1, 0, norm_end);
    return;
  }

  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    if (f->in_recovery_lane) outputs->AddRange(4, db_vc, db_vc, 100);
    else outputs->AddRange(4, 0, norm_end);
    return;
  }

  vector<int> mports;
  torus_min_ports(cur, dst, gK, mports);

  // If packet is on the Deadlock Buffer lane: strictly minimal routing on db_vc!
  if (f->in_recovery_lane) {
    int p = mports[RandomInt((int)mports.size() - 1)];
    outputs->AddRange(p, db_vc, db_vc, 100);
    return;
  }

  // Unrestricted fully adaptive across all normal edge VCs [0..norm_end]
  for (size_t i = 0; i < mports.size(); ++i) {
    outputs->AddRange(mports[i], 0, norm_end, 10);
  }

  // If M > 0 (e.g. DISHA M=3): also allow non-minimal ports if misroutes < M
  if (gDishaMaxMisroutes > 0 && f->misroutes < gDishaMaxMisroutes) {
    for (int p = 0; p < 4; ++p) {
      if (find(mports.begin(), mports.end(), p) == mports.end()) {
        // Lower priority than minimal ports; increment misroute conservatively if chosen
        outputs->AddRange(p, 0, norm_end, 1);
      }
    }
    // Check if minimal ports are all congested -> record misroute intent
    bool min_free = false;
    const IQRouter *iq = dynamic_cast<const IQRouter *>(r);
    if (iq) {
      for (size_t i = 0; i < mports.size(); ++i) {
        for (int v = 0; v <= norm_end; ++v) {
          if (iq->IsNextBufAvailable(mports[i], v)) { min_free = true; break; }
        }
        if (min_free) break;
      }
      if (!min_free) ++f->misroutes;
    }
  }
}

void duato_torus(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // Duato's fully adaptive protocol on 2D Torus:
  // VCs [0..1] = deterministic dateline escape subnetwork (DOR + wraparound VC0->VC1)
  // VCs [2..gNumVCs-1] = unrestricted fully adaptive minimal!
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }

  vector<int> mports;
  torus_min_ports(cur, dst, gK, mports);

  // Adaptive VCs [2..gNumVCs-1] on all minimal ports (higher priority)
  if (gNumVCs > 2) {
    for (size_t i = 0; i < mports.size(); ++i) {
      outputs->AddRange(mports[i], 2, gNumVCs - 1, 10);
    }
  }

  // Escape DOR subnetwork on VCs [0..1] with dateline at coordinate 0
  int cx = cur % gK, cy = cur / gK;
  int dx = dst % gK, dy = dst / gK;
  int esc_port = -1;
  int esc_vc = 0;
  if (cx != dx) {
    int east = (dx - cx + gK) % gK;
    int west = (cx - dx + gK) % gK;
    esc_port = (east <= west) ? 0 : 1;
    bool wraps = (esc_port == 0) ? (dx < cx) : (dx > cx);
    esc_vc = (wraps && ((esc_port == 0 && cx == gK - 1) || (esc_port == 1 && cx == 0) || f->vc == 1)) ? 1 : 0;
  } else {
    int south = (dy - cy + gK) % gK;
    int north = (cy - dy + gK) % gK;
    esc_port = (south <= north) ? 2 : 3;
    bool wraps = (esc_port == 2) ? (dy < cy) : (dy > cy);
    esc_vc = (wraps && ((esc_port == 2 && cy == gK - 1) || (esc_port == 3 && cy == 0) || f->vc == 1)) ? 1 : 0;
  }
  esc_vc = min(esc_vc, gNumVCs - 1);
  outputs->AddRange(esc_port, esc_vc, esc_vc, 1);
}

void turn_torus(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // Negative-First Turn Model + dateline VC [0..1] on 2D Torus
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  int cx = cur % gK, cy = cur / gK;
  int dx = dst % gK, dy = dst / gK;
  int half = max(1, gNumVCs / 2);
  // Negative-first: take West (1) or North (3) before East (0) or South (2)
  vector<int> cand;
  if (dx < cx) cand.push_back(1);
  if (dy < cy) cand.push_back(3);
  if (cand.empty()) {
    if (dx > cx) cand.push_back(0);
    if (dy > cy) cand.push_back(2);
  }
  if (cand.empty()) cand.push_back(0);
  for (size_t i = 0; i < cand.size(); ++i) {
    outputs->AddRange(cand[i], 0, half - 1);
  }
}

// ============================================================================
// SPIN (ISCA 2018), SWAP (MICRO 2019), DRAIN (HPCA 2020) on 2D Mesh (Regular & Faulty)
// ============================================================================

static void mesh_minimal_ports(int cur, int dst, vector<int> &ports)
{
  ports.clear();
  if (gMeshHasFaults && gMeshFaultK == gK) {
    ports = gMeshShortestPorts[cur][dst];
    return;
  }
  int cx = cur % gK, cy = cur / gK;
  int dx = dst % gK, dy = dst / gK;
  if (dx > cx) ports.push_back(0);
  else if (dx < cx) ports.push_back(1);
  if (dy > cy) ports.push_back(2);
  else if (dy < cy) ports.push_back(3);
}

void rand_min_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // Fully-Adaptive Random Minimal (deadlock-prone without SPIN/SWAP/DRAIN)
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  vector<int> mports;
  mesh_minimal_ports(cur, dst, mports);
  if (mports.empty()) mports.push_back(0);
  int pick = mports[RandomInt((int)mports.size() - 1)];
  outputs->AddRange(pick, 0, gNumVCs - 1);
}

void favors_min_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // SPIN's FAvORS_Min: among minimal ports, pick one with a free next-hop VC;
  // otherwise pick the minimal port with the most available credits (least active).
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  vector<int> mports;
  mesh_minimal_ports(cur, dst, mports);
  if (mports.empty()) mports.push_back(0);

  const IQRouter *iq = dynamic_cast<const IQRouter *>(r);
  if (iq && mports.size() > 1) {
    vector<int> free_ports;
    int best_port = mports[0];
    int best_avail = -1;
    for (size_t i = 0; i < mports.size(); ++i) {
      int p = mports[i];
      int avail_sum = 0;
      bool has_free = false;
      for (int v = 0; v < gNumVCs; ++v) {
        if (iq->IsNextBufAvailable(p, v)) has_free = true;
        avail_sum += iq->GetNextBufAvailable(p, v);
      }
      if (has_free) free_ports.push_back(p);
      if (avail_sum > best_avail) {
        best_avail = avail_sum;
        best_port = p;
      }
    }
    if (!free_ports.empty()) {
      int p = free_ports[RandomInt((int)free_ports.size() - 1)];
      outputs->AddRange(p, 0, gNumVCs - 1, 10);
      for (size_t i = 0; i < mports.size(); ++i) {
        if (mports[i] != p) outputs->AddRange(mports[i], 0, gNumVCs - 1, 1);
      }
    } else {
      outputs->AddRange(best_port, 0, gNumVCs - 1, 10);
      for (size_t i = 0; i < mports.size(); ++i) {
        if (mports[i] != best_port) outputs->AddRange(mports[i], 0, gNumVCs - 1, 1);
      }
    }
    return;
  }
  for (size_t i = 0; i < mports.size(); ++i) {
    outputs->AddRange(mports[i], 0, gNumVCs - 1);
  }
}

void up_down_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  int out_p = (gMeshHasFaults && gMeshFaultK == gK) ? gMeshUpDownPort[cur][dst] : -1;
  if (out_p < 0) {
    int cx = cur % gK, cy = cur / gK;
    int dx = dst % gK, dy = dst / gK;
    if (dx > cx) out_p = 0;
    else if (dx < cx) out_p = 1;
    else if (dy > cy) out_p = 2;
    else out_p = 3;
  }
  outputs->AddRange(out_p, 0, gNumVCs - 1);
}

void escape_vc_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // Duato's Escape VC:
  // VC 0 = deterministic escape (DOR on regular mesh, Up*/Down* on faulty mesh)
  // VCs [1..gNumVCs-1] = fully adaptive minimal (fault-aware)
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  if (gNumVCs > 1) {
    vector<int> mports;
    mesh_minimal_ports(cur, dst, mports);
    for (size_t i = 0; i < mports.size(); ++i) {
      outputs->AddRange(mports[i], 1, gNumVCs - 1, 10);
    }
  }
  // Escape VC 0
  int esc_p = -1;
  if (gMeshHasFaults && gMeshFaultK == gK) {
    esc_p = gMeshUpDownPort[cur][dst];
  } else {
    int cx = cur % gK, cy = cur / gK;
    int dx = dst % gK, dy = dst / gK;
    if (dx > cx) esc_p = 0;
    else if (dx < cx) esc_p = 1;
    else if (dy > cy) esc_p = 2;
    else esc_p = 3;
  }
  outputs->AddRange(esc_p, 0, 0, 1);
}

void westfirst_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  int cx = cur % gK, cy = cur / gK;
  int dx = dst % gK, dy = dst / gK;
  if (dx < cx) {
    outputs->AddRange(1, 0, gNumVCs - 1);
  } else {
    if (dx > cx) outputs->AddRange(0, 0, gNumVCs - 1);
    if (dy > cy) outputs->AddRange(2, 0, gNumVCs - 1);
    if (dy < cy) outputs->AddRange(3, 0, gNumVCs - 1);
  }
}

void drain_escape_mesh(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // DRAIN routing: fully-adaptive random minimal across ALL VCs, with no turn restrictions on VC 0!
  // (Per DRAIN paper: packets in escape VC 0 stay in VC 0; non-escape VCs may enter VC 0 or stay in non-escape.)
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dst = f->dest;
  if (cur == dst) {
    outputs->AddRange(4, 0, gNumVCs - 1);
    return;
  }
  vector<int> mports;
  mesh_minimal_ports(cur, dst, mports);
  if (mports.empty()) mports.push_back(0);
  int pick = mports[RandomInt((int)mports.size() - 1)];
  if (f->vc == 0) {
    outputs->AddRange(pick, 0, 0);
  } else {
    outputs->AddRange(pick, 0, gNumVCs - 1);
  }
}

// ============================================================================
// SPIN Dragonfly Routing: ugal_spin_dragonflynew & favors_nmin_dragonflynew
// ============================================================================

extern int gP, gA, gG;
extern int dragonfly_port(int rID, int source, int dest);
extern int dragonflynew_hopcnt(int src, int dest);

void ugal_spin_dragonflynew(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // UGAL with all VCs freely usable (no Dally VC escalation restrictions; SPIN resolves cycles!)
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dest = f->dest;
  int _grp_num_nodes = gA * gP;
  int grp_ID = cur / gA;
  int dest_grp = dest / _grp_num_nodes;

  if (f->ph == -1) {
    int out_min = dragonfly_port(cur, f->src, dest);
    int q_min = r->GetUsedCredit(out_min);
    int intm = RandomInt(gG * _grp_num_nodes - 1);
    int out_val = dragonfly_port(cur, f->src, intm);
    int q_val = r->GetUsedCredit(out_val);
    int h_min = dragonflynew_hopcnt(f->src, dest);
    int h_val = dragonflynew_hopcnt(f->src, intm) + dragonflynew_hopcnt(intm, dest);
    if (grp_ID != dest_grp && (h_min * (q_min + 1) > h_val * (q_val + 1) + 4)) {
      f->ph = 1;
      f->intm = intm;
    } else {
      f->ph = 0;
    }
  }
  if (f->ph == 1 && (cur / gA == f->intm / _grp_num_nodes)) {
    f->ph = 0;
  }
  int target = (f->ph == 1) ? f->intm : dest;
  int out_port = dragonfly_port(cur, f->src, target);
  outputs->AddRange(out_port, 0, gNumVCs - 1);
}

void favors_nmin_dragonflynew(const Router *r, const Flit *f, int in_channel, OutputSet *outputs, bool inject)
{
  // SPIN's 1-VC FAvORS_NMin on Dragonfly
  outputs->Clear();
  if (inject) {
    outputs->AddRange(-1, 0, gNumVCs - 1);
    return;
  }
  int cur = r->GetID();
  int dest = f->dest;
  int _grp_num_nodes = gA * gP;
  int grp_ID = cur / gA;
  int dest_grp = dest / _grp_num_nodes;

  if (f->ph == -1) {
    int out_min = dragonfly_port(cur, f->src, dest);
    const IQRouter *iq = dynamic_cast<const IQRouter *>(r);
    bool min_free = false;
    if (iq) {
      for (int v = 0; v < gNumVCs; ++v) {
        if (iq->IsNextBufAvailable(out_min, v)) { min_free = true; break; }
      }
    }
    if (min_free || grp_ID == dest_grp) {
      f->ph = 0;
    } else {
      int intm = RandomInt(gG * _grp_num_nodes - 1);
      int out_val = dragonfly_port(cur, f->src, intm);
      int h_min = dragonflynew_hopcnt(f->src, dest);
      int h_val = dragonflynew_hopcnt(f->src, intm) + dragonflynew_hopcnt(intm, dest);
      int q_min = r->GetUsedCredit(out_min);
      int q_val = r->GetUsedCredit(out_val);
      if (h_min + q_min > h_val + q_val) {
        f->ph = 1;
        f->intm = intm;
      } else {
        f->ph = 0;
      }
    }
  }
  if (f->ph == 1 && (cur / gA == f->intm / _grp_num_nodes)) {
    f->ph = 0;
  }
  int target = (f->ph == 1) ? f->intm : dest;
  int out_port = dragonfly_port(cur, f->src, target);
  outputs->AddRange(out_port, 0, gNumVCs - 1);
}

void RegisterRecoveryRoutingFunctions(const Configuration &config)
{
  gDishaMaxMisroutes = config.GetInt("disha_max_misroutes");

  // DISHA & Torus baselines
  gRoutingFunctionMap["disha_torus"] = &disha_torus;
  gRoutingFunctionMap["duato_torus"] = &duato_torus;
  gRoutingFunctionMap["turn_torus"]  = &turn_torus;

  // SPIN / SWAP / DRAIN & Mesh baselines
  gRoutingFunctionMap["rand_min_mesh"]     = &rand_min_mesh;
  gRoutingFunctionMap["favors_min_mesh"]   = &favors_min_mesh;
  gRoutingFunctionMap["up_down_mesh"]      = &up_down_mesh;
  gRoutingFunctionMap["escape_vc_mesh"]    = &escape_vc_mesh;
  gRoutingFunctionMap["westfirst_mesh"]    = &westfirst_mesh;
  gRoutingFunctionMap["drain_escape_mesh"] = &drain_escape_mesh;

  // SPIN Dragonfly
  gRoutingFunctionMap["ugal_spin_dragonflynew"]   = &ugal_spin_dragonflynew;
  gRoutingFunctionMap["favors_nmin_dragonflynew"] = &favors_nmin_dragonflynew;
}

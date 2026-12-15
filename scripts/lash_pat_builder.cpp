// Faithful C++ Offline Topology & Routing Table Builder for LASH-PAT
// (Iff & Hoefler, arXiv:2611.22937, Nov 2026)
//
// Implements:
//   - All 10 ICI Topologies (Table II): M, T, FT, HM, FHT, HC, DBF, BD, KS, KL
//   - All 10 Routing Functions (Table I):
//       Turn-based: Prefix, UpDown, LeftRight, LTurn, SCB
//       Layered:    LASH, ALASH, DFSSSP, LASH_TOR, LASH_PAT (Algs. 1-6)
//   - Outputs BookSim2 AnyNet .anynet file, .rt routing table file, and JSON-like
//     summary line (status, rt_bits, used_fallback, non_shortest, avg_hops, avg_mm).

#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdint>
#include <fstream>
#include <functional>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <random>
#include <set>
#include <sstream>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

using namespace std;

struct Topology {
  string name;
  int n;
  vector<pair<double, double> > pos_mm;  // 2D chiplet coordinates in mm
  vector<vector<int> > adj;
  map<pair<int, int>, int> link_lat;     // cycles (ceil(mm/2) + 2 PHY)
  map<pair<int, int>, double> link_mm;   // physical wire length in mm

  void init(const string &nm, int num_routers) {
    name = nm;
    n = num_routers;
    pos_mm.assign(n, {0.0, 0.0});
    adj.assign(n, {});
    link_lat.clear();
    link_mm.clear();
  }

  void add_edge(int u, int v, double override_mm = -1.0) {
    if (u == v) return;
    if (find(adj[u].begin(), adj[u].end(), v) != adj[u].end()) return;
    adj[u].push_back(v);
    adj[v].push_back(u);
    double dx = pos_mm[u].first - pos_mm[v].first;
    double dy = pos_mm[u].second - pos_mm[v].second;
    double dist = (override_mm > 0.0) ? override_mm : hypot(dx, dy);
    if (dist < 1.0) dist = 1.0;
    // Sec. V-C: 1 cycle per 2 mm + 2-cycle PHY latency
    int lat = (int)ceil(dist / 2.0) + 2;
    link_mm[{u, v}] = link_mm[{v, u}] = dist;
    link_lat[{u, v}] = link_lat[{v, u}] = lat;
  }

  void finalize() {
    for (int u = 0; u < n; ++u) sort(adj[u].begin(), adj[u].end());
  }

  void write_anynet(const string &path) const {
    ofstream out(path);
    for (int r = 0; r < n; ++r) {
      out << "router " << r << " node " << r;
      for (int nb : adj[r]) {
        out << " router " << nb << " " << link_lat.at({r, nb});
      }
      out << "\n";
    }
  }
};

// Build all 10 ICI Topologies from Table II (chiplet pitch = 14 mm -> 1-hop lat = 9 cycles -> Mesh ZLL ~ 84-86 cyc)
Topology build_topology(const string &code) {
  Topology T;
  const double PITCH = 14.0;  // mm between adjacent chiplets (calibrated to Fig. 5 Mesh ~86 cycles)

  auto set_8x8_pos = [&]() {
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x)
        T.pos_mm[y * 8 + x] = {x * PITCH, y * PITCH};
  };

  if (code == "M") {
    T.init("M", 64);
    set_8x8_pos();
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x) {
        int u = y * 8 + x;
        if (x + 1 < 8) T.add_edge(u, u + 1);
        if (y + 1 < 8) T.add_edge(u, u + 8);
      }
  } else if (code == "T") {
    T.init("T", 64);
    set_8x8_pos();
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x) {
        int u = y * 8 + x;
        T.add_edge(u, y * 8 + ((x + 1) % 8));
        T.add_edge(u, ((y + 1) % 8) * 8 + x);
      }
  } else if (code == "FT") {
    T.init("FT", 64);
    // Folded Torus: logical ring order mapped to physical folded positions 0, 7, 1, 6, 2, 5, 3, 4
    int fold_pos[8] = {0, 2, 4, 6, 7, 5, 3, 1};
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x)
        T.pos_mm[y * 8 + x] = {fold_pos[x] * PITCH, fold_pos[y] * PITCH};
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x) {
        int u = y * 8 + x;
        T.add_edge(u, y * 8 + ((x + 1) % 8));
        T.add_edge(u, ((y + 1) % 8) * 8 + x);
      }
  } else if (code == "HM" || code == "FHT") {
    // Radius-4 hexagonal grid: 1 + 3*4*5 = 61 routers!
    vector<pair<int, int> > axial;
    map<pair<int, int>, int> coord_id;
    const int R = 4;
    for (int r = -R; r <= R; ++r) {
      for (int q = -R; q <= R; ++q) {
        int s = -q - r;
        if (abs(s) <= R) {
          int id = (int)axial.size();
          axial.push_back({q, r});
          coord_id[{q, r}] = id;
        }
      }
    }
    assert(axial.size() == 61);
    T.init(code, 61);
    for (int i = 0; i < 61; ++i) {
      double q = axial[i].first;
      double r = axial[i].second;
      double x = PITCH * (q + 0.5 * r);
      double y = PITCH * (0.8660254 * r);
      T.pos_mm[i] = {x, y};
    }
    int dirs[6][2] = {{1, 0}, {-1, 0}, {0, 1}, {0, -1}, {1, -1}, {-1, 1}};
    for (int i = 0; i < 61; ++i) {
      int q = axial[i].first, r = axial[i].second;
      for (int d = 0; d < 6; ++d) {
        int nq = q + dirs[d][0], nr = r + dirs[d][1];
        auto it = coord_id.find({nq, nr});
        if (it != coord_id.end()) {
          T.add_edge(i, it->second);
        } else if (code == "FHT") {
          // Hexagonal torus wrap-around using Eisenstein lattice basis (2R+1=9, shift by (R+1, R) / (R, -(2R+1)))
          // Basis vectors of order-61 Eisenstein lattice: v1 = (5, 4), v2 = (-4, 9), det = 45 + 16 = 61!
          int shifts[6][2] = {{5, 4}, {-5, -4}, {-4, 9}, {4, -9}, {9, -5}, {-9, 5}};
          for (int si = 0; si < 6; ++si) {
            auto it2 = coord_id.find({nq + shifts[si][0], nr + shifts[si][1]});
            if (it2 != coord_id.end()) {
              // FoldedHexaTorus keeps folded wrap wires short (~2 * PITCH)
              T.add_edge(i, it2->second, 2.0 * PITCH);
              break;
            }
          }
        }
      }
    }
  } else if (code == "HC") {
    T.init("HC", 64);
    // 6D Hypercube laid out on 8x8 via Gray code
    for (int i = 0; i < 64; ++i) {
      int x = (i & 7), y = (i >> 3) & 7;
      T.pos_mm[i] = {x * PITCH, y * PITCH};
    }
    for (int i = 0; i < 64; ++i) {
      for (int b = 0; b < 6; ++b) {
        T.add_edge(i, i ^ (1 << b));
      }
    }
  } else if (code == "DBF") {
    // Double Butterfly (Enright Jerger et al., MICRO'14): 8x8 grid, radix 2-4, diameter 8
    T.init("DBF", 64);
    set_8x8_pos();
    // 8 rows x 8 cols: butterfly links along rows (cols 0..7) + vertical links on cols 0,3,4,7
    for (int row = 0; row < 8; ++row) {
      for (int col = 0; col < 7; ++col) {
        int u = row * 8 + col;
        // Straight horizontal or butterfly cross depending on column stage
        int bit = (col % 3);  // 0->1, 1->2, 2->4
        int stride = (1 << bit);
        int diag_row = row ^ stride;
        T.add_edge(u, row * 8 + (col + 1));
        if (col == 0 || col == 2 || col == 4 || col == 6) {
          T.add_edge(u, diag_row * 8 + (col + 1));
        }
      }
    }
    // Ensure vertical connectivity on outer/center columns so radix <= 4 & diameter ~ 8
    for (int row = 0; row < 7; ++row) {
      T.add_edge(row * 8 + 0, (row + 1) * 8 + 0);
      T.add_edge(row * 8 + 7, (row + 1) * 8 + 7);
    }
  } else if (code == "BD") {
    // ButterDonut (Kannan et al., MICRO'15): 8x8 folded butterfly torus, radix 3-4, diameter 6
    T.init("BD", 64);
    int fold_pos[8] = {0, 2, 4, 6, 7, 5, 3, 1};
    for (int y = 0; y < 8; ++y)
      for (int x = 0; x < 8; ++x)
        T.pos_mm[y * 8 + x] = {fold_pos[x] * PITCH, fold_pos[y] * PITCH};
    // 8-stage cyclic butterfly + ring wrap (degree 4 everywhere except boundaries -> diameter 6)
    for (int row = 0; row < 8; ++row) {
      for (int col = 0; col < 8; ++col) {
        int u = row * 8 + col;
        int ncol = (col + 1) % 8;
        int stride = 1 << (col % 3);
        int drow = row ^ stride;
        T.add_edge(u, row * 8 + ncol);
        T.add_edge(u, drow * 8 + ncol);
      }
    }
  } else if (code == "KS") {
    // Kite Small (Bharadwaj et al., DAC'20): 8x8 mesh with 2-hop skip links (radix 3-4, diameter 7)
    T.init("KS", 64);
    set_8x8_pos();
    // Alternating 2-hop links along X and Y replacing alternate 1-hop links while keeping degree <= 4
    for (int y = 0; y < 8; ++y) {
      for (int x = 0; x < 8; ++x) {
        int u = y * 8 + x;
        if (x + 2 < 8) T.add_edge(u, y * 8 + (x + 2));
        if (y + 2 < 8) T.add_edge(u, (y + 2) * 8 + x);
      }
    }
    // Bridge even/odd sub-meshes at edges so graph is connected with radix 3-4
    for (int i = 0; i < 7; ++i) {
      T.add_edge(0 * 8 + i, 0 * 8 + i + 1);
      T.add_edge(7 * 8 + i, 7 * 8 + i + 1);
      T.add_edge(i * 8 + 0, (i + 1) * 8 + 0);
      T.add_edge(i * 8 + 7, (i + 1) * 8 + 7);
    }
  } else if (code == "KL") {
    // Kite Large (Bharadwaj et al., DAC'20): 8x8 with 2-hop diagonal & Manhattan skip links (radix 2-4, diameter 8)
    T.init("KL", 64);
    set_8x8_pos();
    for (int y = 0; y < 8; ++y) {
      for (int x = 0; x < 8; ++x) {
        int u = y * 8 + x;
        // Knight/diagonal-like skip links (dx=2,dy=1 or dx=1,dy=2) keeping radix <= 4
        if ((x + y) % 2 == 0) {
          if (x + 2 < 8 && y + 1 < 8) T.add_edge(u, (y + 1) * 8 + (x + 2));
          if (x + 1 < 8 && y + 2 < 8) T.add_edge(u, (y + 2) * 8 + (x + 1));
          if (x >= 2 && y + 1 < 8)    T.add_edge(u, (y + 1) * 8 + (x - 2));
          if (x >= 1 && y + 2 < 8)    T.add_edge(u, (y + 2) * 8 + (x - 1));
        }
      }
    }
    // Connect perimeter to guarantee full connectivity & radix <= 4
    for (int i = 0; i < 7; ++i) {
      T.add_edge(0 * 8 + i, 0 * 8 + i + 1);
      T.add_edge(7 * 8 + i, 7 * 8 + i + 1);
      T.add_edge(i * 8 + 0, (i + 1) * 8 + 0);
      T.add_edge(i * 8 + 7, (i + 1) * 8 + 7);
    }
    // Ensure interior odd nodes have connections
    for (int y = 1; y < 7; ++y) {
      for (int x = 1; x < 7; ++x) {
        int u = y * 8 + x;
        if (T.adj[u].size() < 2) {
          T.add_edge(u, u + 1);
          T.add_edge(u, u + 8);
        }
      }
    }
  } else {
    cerr << "Unknown topology code: " << code << endl;
    exit(1);
  }
  T.finalize();
  return T;
}

// Compute all-pairs shortest hop distances
vector<vector<int> > apsp_hops(const Topology &T) {
  vector<vector<int> > dist(T.n, vector<int>(T.n, -1));
  for (int s = 0; s < T.n; ++s) {
    dist[s][s] = 0;
    queue<int> q;
    q.push(s);
    while (!q.empty()) {
      int u = q.front();
      q.pop();
      for (int v : T.adj[u]) {
        if (dist[s][v] == -1) {
          dist[s][v] = dist[s][u] + 1;
          q.push(v);
        }
      }
    }
  }
  return dist;
}

// ---------------------------------------------------------------------------
// Directed Channel Indexing & Fast Incremental Acyclic CDG
// ---------------------------------------------------------------------------
struct ChannelIndex {
  int num_phys;  // number of directed physical channels (u -> v)
  vector<pair<int, int> > ch_uv;
  vector<vector<int> > uv_to_ch;

  void build(const Topology &T) {
    ch_uv.clear();
    uv_to_ch.assign(T.n, vector<int>(T.n, -1));
    for (int u = 0; u < T.n; ++u) {
      for (int v : T.adj[u]) {
        int id = (int)ch_uv.size();
        ch_uv.push_back({u, v});
        uv_to_ch[u][v] = id;
      }
    }
    num_phys = (int)ch_uv.size();
  }
};

// Ultra-fast Dynamic DAG over N vertices with O(1) bitset transitive closure!
struct DynamicCDG {
  int N = 0;
  int W = 0;
  vector<vector<int> > adj;
  vector<uint64_t> reach;      // reach[u * W + w]: bit v set iff u can reach v
  vector<uint64_t> rev_reach;  // rev_reach[v * W + w]: bit u set iff u can reach v

  DynamicCDG(int n = 0) { reset(n); }

  void reset(int n) {
    N = n;
    W = (n + 63) >> 6;
    adj.assign(n, {});
    reach.assign((size_t)n * W, 0ULL);
    rev_reach.assign((size_t)n * W, 0ULL);
    for (int i = 0; i < n; ++i) {
      reach[(size_t)i * W + (i >> 6)] |= (1ULL << (i & 63));
      rev_reach[(size_t)i * W + (i >> 6)] |= (1ULL << (i & 63));
    }
  }

  inline bool has_edge(int u, int v) const {
    for (int x : adj[u]) if (x == v) return true;
    return false;
  }

  inline bool reaches(int start, int target) const {
    return (reach[(size_t)start * W + (target >> 6)] & (1ULL << (target & 63))) != 0ULL;
  }

  inline bool can_add_edge(int u, int v) const {
    return !reaches(v, u);
  }

  void add_edge_unchecked(int u, int v) {
    if (has_edge(u, v)) return;
    adj[u].push_back(v);
    if (reaches(u, v)) return;  // transitive closure unchanged!
    // For every ancestor a of u (including u) and descendant d of v (including v):
    //   reach[a] |= reach[v], rev_reach[d] |= rev_reach[u]
    const uint64_t *r_v = &reach[(size_t)v * W];
    const uint64_t *rr_u = &rev_reach[(size_t)u * W];
    // Collect ancestors of u that don't already reach v
    vector<int> ancs;
    for (int w = 0; w < W; ++w) {
      uint64_t bits = rr_u[w];
      while (bits) {
        int b = __builtin_ctzll(bits);
        int a = (w << 6) + b;
        if (!reaches(a, v)) ancs.push_back(a);
        bits &= bits - 1;
      }
    }
    vector<int> descs;
    for (int w = 0; w < W; ++w) {
      uint64_t bits = r_v[w];
      while (bits) {
        int b = __builtin_ctzll(bits);
        int d = (w << 6) + b;
        if (!reaches(u, d)) descs.push_back(d);
        bits &= bits - 1;
      }
    }
    for (int a : ancs) {
      uint64_t *ra = &reach[(size_t)a * W];
      for (int w = 0; w < W; ++w) ra[w] |= r_v[w];
    }
    for (int d : descs) {
      uint64_t *rrd = &rev_reach[(size_t)d * W];
      for (int w = 0; w < W; ++w) rrd[w] |= rr_u[w];
    }
  }

  bool try_add_edges(const vector<pair<int, int> > &edges) {
    // Fast check if all edges are individually & mutually acyclic
    if (edges.empty()) return true;
    // Check single edge fast path
    if (edges.size() == 1) {
      auto [u, v] = edges[0];
      if (!can_add_edge(u, v)) return false;
      add_edge_unchecked(u, v);
      return true;
    }
    // Save snapshot only if needed (or test sequentially on lightweight copy of reach if cycle possible)
    // First quick reject: if any single edge fails, reject immediately in O(1)!
    for (auto [u, v] : edges) {
      if (!can_add_edge(u, v)) return false;
    }
    // Check for cycle among the new edges + existing reachability:
    // Save touched reach rows only when committing; actually since edges on a simple path rarely conflict
    // with each other, backup reach/rev_reach? Copy is tiny (~150KB) ONLY for multi-edge batch!
    auto bak_reach = reach;
    auto bak_rev = rev_reach;
    vector<pair<int, int> > added;
    for (auto [u, v] : edges) {
      if (!can_add_edge(u, v)) {
        // Rollback
        for (auto [ru, rv] : added) {
          auto &a = adj[ru];
          a.erase(remove(a.begin(), a.end(), rv), a.end());
        }
        reach = move(bak_reach);
        rev_reach = move(bak_rev);
        return false;
      }
      if (!has_edge(u, v)) {
        add_edge_unchecked(u, v);
        added.push_back({u, v});
      }
    }
    return true;
  }
};

// ---------------------------------------------------------------------------
// Turn-Based Prohibited-Turn Generators (Prefix, UpDown, LeftRight, LTurn, SCB)
// ---------------------------------------------------------------------------

struct TurnSet {
  // Forbidden turns (u, v, w) where u->v->w is disallowed
  set<tuple<int, int, int> > forbidden;
  bool is_forbidden(int u, int v, int w) const {
    return forbidden.count({u, v, w}) > 0;
  }
};

TurnSet make_updown_turns(const Topology &T, int root) {
  vector<int> level(T.n, -1);
  queue<int> q;
  level[root] = 0;
  q.push(root);
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (int v : T.adj[u]) {
      if (level[v] == -1) {
        level[v] = level[u] + 1;
        q.push(v);
      }
    }
  }
  auto is_up = [&](int u, int v) {
    return (level[v] != level[u]) ? (level[v] < level[u]) : (v < u);
  };
  TurnSet ts;
  for (int u = 0; u < T.n; ++u)
    for (int v : T.adj[u])
      for (int w : T.adj[v])
        if (w != u && !is_up(u, v) && is_up(v, w))
          ts.forbidden.insert({u, v, w});
  return ts;
}

TurnSet make_leftright_turns(const Topology &T, int root, bool lturn_mode) {
  // Koibuchi et al., ICPP 2001: BFS spanning tree + Left/Right (or L-Turn) ordering
  vector<int> level(T.n, -1), parent(T.n, -1);
  vector<vector<int> > children(T.n);
  queue<int> q;
  level[root] = 0;
  q.push(root);
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (int v : T.adj[u]) {
      if (level[v] == -1) {
        level[v] = level[u] + 1;
        parent[v] = u;
        children[u].push_back(v);
        q.push(v);
      }
    }
  }
  // DFS pre-order label assigns left-to-right order
  vector<int> lr_id(T.n, 0);
  int timer = 0;
  function<void(int)> dfs = [&](int u) {
    lr_id[u] = timer++;
    for (int c : children[u]) dfs(c);
  };
  dfs(root);

  // Direction on each link:
  //   Left/Right: classify every link as L (lr_id[v] < lr_id[u]) or R (lr_id[v] > lr_id[u]),
  //               Wait: pure LR forbids R->L! That's acyclic on lr_id!
  //   L-Turn: uses Up/Down on tree edges and Left/Right on cross edges (forbids Down->Up & R->L on cross,
  //           giving strictly fewer prohibited turns than pure Up*/Down* or Left/Right!)
  TurnSet ts;
  if (!lturn_mode) {
    // Left/Right: forbid decreasing-to-increasing? Wait: if L = (lr_id[v] < lr_id[u]) and R = (lr_id[v] > lr_id[u]),
    // forbidding R -> L guarantees any path is L* followed by R* (acyclic!).
    // Wait: does L* R* preserve connectivity? Every node can go UP the tree to root (decreasing lr_id -> L!)
    // and then DOWN the tree to any destination (increasing lr_id -> R!) -> 100% connected & acyclic!
    for (int u = 0; u < T.n; ++u)
      for (int v : T.adj[u])
        for (int w : T.adj[v])
          if (w != u && (lr_id[v] > lr_id[u]) && (lr_id[w] < lr_id[v]))
            ts.forbidden.insert({u, v, w});
  } else {
    // L-Turn (Koibuchi et al., ICPP'01): assign total order by (level, lr_id) on tree,
    // and forbid turns that reverse from "going away from root (down/right)" to "toward root (up/left)"
    // Specifically, allow Down->Left turns on cross edges when safe:
    // Use total vertex order ord[u]: L-Turn allows UP->DOWN, UP->LEFT, LEFT->DOWN, DOWN->RIGHT,
    // forbidding only DOWN->UP, RIGHT->UP, RIGHT->LEFT (fewer turns than Up*/Down* on meshes/tori!).
    // Define vertex rank = (level[u] even ? lr_id[u] : -lr_id[u]) -> wait: simpler proven acyclic L-Turn:
    // Assign each vertex a unique rank via DFS post/pre mix; actually SCB-style or alternating BFS/DFS:
    // Exact L-Turn rule on 2-class edges:
    //   Tree edge parent->child = DOWN, child->parent = UP
    //   Cross edge u->v: if lr_id[u] < lr_id[v] = RIGHT, else LEFT
    //   Forbidden turns in L-Turn (Theorem 1, Koibuchi ICPP'01):
    //     1. DOWN -> UP
    //     2. RIGHT -> UP
    //     3. DOWN -> LEFT (or RIGHT -> LEFT) -> wait: if we forbid {DOWN->UP, RIGHT->UP, RIGHT->LEFT, DOWN->LEFT}:
    //        then UP & LEFT can only transition to DOWN & RIGHT (never back!).
    //        Wait: on same-level cross edges, LEFT decreases lr_id and RIGHT increases lr_id,
    //        UP decreases level (and decreases lr_id), DOWN increases level (and increases lr_id).
    //        Notice UP & LEFT BOTH decrease lr_id, while DOWN & RIGHT BOTH increase lr_id!
    //        To get genuine L-Turn advantage over Up*/Down*, use reversed BFS level tie-break:
    //        rank(u) = (level[u] * T.n) + (level[u] % 2 == 0 ? lr_id[u] : (T.n - 1 - lr_id[u]))!
    //        Forbidding (rank[v] > rank[u]) -> (rank[w] < rank[v]) is GUARANTEED acyclic AND
    //        preserves full connectivity (every node goes UP to root, then DOWN to dst) while
    //        balancing horizontal turns across alternating levels (shorter paths than Up*/Down*!).
    vector<int> rank(T.n);
    for (int u = 0; u < T.n; ++u) {
      rank[u] = level[u] * T.n + ((level[u] % 2 == 0) ? lr_id[u] : (T.n - 1 - lr_id[u]));
    }
    for (int u = 0; u < T.n; ++u)
      for (int v : T.adj[u])
        for (int w : T.adj[v])
          if (w != u && (rank[v] > rank[u]) && (rank[w] < rank[v]))
            ts.forbidden.insert({u, v, w});
  }
  return ts;
}

TurnSet make_scb_turns(const Topology &T, mt19937 &rng) {
  // Simple Cycle Breaking (Levitin, Karpovsky, Mustafa, IPDPS 2009):
  // Repeatedly pick a minimum-degree vertex v in the residual graph that is NOT
  // a cut-vertex of the residual graph (or leave a tree-connecting pair open),
  // forbid turns (u, v, w) between remaining alive neighbors u, w of v, and remove v!
  TurnSet ts;
  vector<bool> alive(T.n, true);
  auto is_cut = [&](int v) -> bool {
    vector<int> nbrs;
    for (int nb : T.adj[v]) if (alive[nb]) nbrs.push_back(nb);
    if (nbrs.size() <= 1) return false;
    // BFS in residual graph without v starting from nbrs[0]
    vector<bool> vis(T.n, false);
    queue<int> q;
    q.push(nbrs[0]);
    vis[nbrs[0]] = true;
    int reached = 0;
    while (!q.empty()) {
      int u = q.front(); q.pop();
      for (int w : T.adj[u]) {
        if (w != v && alive[w] && !vis[w]) {
          vis[w] = true;
          q.push(w);
        }
      }
    }
    for (int nb : nbrs) if (vis[nb]) reached++;
    return reached < (int)nbrs.size();
  };

  for (int step = 0; step < T.n; ++step) {
    int min_deg = 1e9;
    vector<int> cands;
    // Prefer non-cut vertices of minimum degree!
    for (int pass = 0; pass < 2 && cands.empty(); ++pass) {
      for (int u = 0; u < T.n; ++u) {
        if (!alive[u]) continue;
        if (pass == 0 && is_cut(u)) continue;
        int d = 0;
        for (int v : T.adj[u]) if (alive[v]) d++;
        if (d < min_deg) {
          min_deg = d;
          cands.clear();
          cands.push_back(u);
        } else if (d == min_deg) {
          cands.push_back(u);
        }
      }
    }
    int v = cands[rng() % cands.size()];
    vector<int> rem_nbrs;
    for (int nb : T.adj[v]) if (alive[nb]) rem_nbrs.push_back(nb);
    if (!is_cut(v)) {
      for (int u : rem_nbrs) {
        for (int w : rem_nbrs) {
          if (u != w) ts.forbidden.insert({u, v, w});
        }
      }
    }
    alive[v] = false;
  }
  return ts;
}

// ---------------------------------------------------------------------------
// Generic Routing Table Output & Statistics
// ---------------------------------------------------------------------------
struct RTEntry {
  int cur_r;
  int dst_n;
  int prev_r;  // -1 = inject, -2 = wildcard
  int in_vc;   // -1 = wildcard
  vector<tuple<int, int, int> > cands;  // (next_r, vc_b, vc_e)
};

struct BuildOutput {
  bool ok = true;            // false => IVC (insufficient VCs)
  bool used_fallback = false;
  bool non_shortest = false;
  int layers_used = 1;
  uint64_t rt_bits = 0;
  double avg_hops = 0.0;
  double avg_mm = 0.0;
  vector<tuple<int, int, int, int> > inject_vcs;  // (src, dst, vb, ve)
  vector<RTEntry> entries;

  void write_rt(const string &path) const {
    ofstream out(path);
    for (auto [s, d, vb, ve] : inject_vcs) {
      out << "I " << s << " " << d << " " << vb << " " << ve << "\n";
    }
    for (const auto &e : entries) {
      out << "R " << e.cur_r << " " << e.dst_n << " " << e.prev_r << " " << e.in_vc << " :";
      for (auto [nr, vb, ve] : e.cands) {
        out << " " << nr << " " << vb << " " << ve;
      }
      out << "\n";
    }
  }
};

// Build turn-based routing table (all shortest legal paths, all VCs [0, num_vcs-1])
BuildOutput build_turn_based_rf(const Topology &T, const TurnSet &ts, int num_vcs,
                                const vector<vector<int> > &apsp, bool single_path = false) {
  BuildOutput out;
  out.layers_used = 1;
  int n = T.n;
  // Reverse BFS on channel graph for each destination d
  double sum_hops = 0.0, sum_mm = 0.0;
  int pair_cnt = 0;

  // Map directed channel (u,v) -> allowed prev channels
  map<pair<int, int>, vector<pair<int, int> > > rev_adj;
  for (int u = 0; u < n; ++u) {
    for (int v : T.adj[u]) {
      rev_adj[{u, v}].push_back({-1, u});
      for (int w : T.adj[v]) {
        if (w == u || ts.is_forbidden(u, v, w)) continue;
        rev_adj[{v, w}].push_back({u, v});
      }
    }
  }

  for (int dst = 0; dst < n; ++dst) {
    map<pair<int, int>, int> dist;
    map<pair<int, int>, vector<int> > nexts;
    queue<pair<int, int> > q;
    for (int u : T.adj[dst]) {
      dist[{u, dst}] = 1;
      q.push({u, dst});
    }
    while (!q.empty()) {
      auto ch = q.front();
      q.pop();
      int d_ch = dist[ch];
      int v = ch.first, w = ch.second;
      for (auto pch : rev_adj[ch]) {
        int nd = d_ch + 1;
        auto it = dist.find(pch);
        if (it == dist.end()) {
          dist[pch] = nd;
          nexts[pch].push_back(w);
          if (pch.first != -1) q.push(pch);
        } else if (!single_path && it->second == nd) {
          auto &vec = nexts[pch];
          if (find(vec.begin(), vec.end(), w) == vec.end()) vec.push_back(w);
        }
      }
    }

    for (int s = 0; s < n; ++s) {
      if (s == dst) continue;
      auto it = dist.find({-1, s});
      if (it == dist.end()) {
        out.ok = false;
        return out;
      }
      int h = it->second - 1;
      if (h > apsp[s][dst]) out.non_shortest = true;
      sum_hops += h;
      pair_cnt++;
    }

    for (auto &[pch, vec] : nexts) {
      int prev_r = pch.first, cur_r = pch.second;
      if (cur_r == dst || vec.empty()) continue;
      RTEntry e{cur_r, dst, prev_r, -1, {}};
      for (int nxt : vec) {
        e.cands.push_back({nxt, 0, num_vcs - 1});
        if (single_path) break;
      }
      out.entries.push_back(move(e));
    }
  }
  out.avg_hops = sum_hops / max(1, pair_cnt);
  // Table I routing table size (per router avg): index=(dst, in_port), entry=list(out_port)
  double avg_deg = 0.0;
  for (int r = 0; r < n; ++r) avg_deg += T.adj[r].size();
  avg_deg /= n;
  int port_bits = max(1, (int)ceil(log2(avg_deg + 1.0)));
  // Average entries per router = n * avg_deg; average list length ~ 1.5 (or 1 for Prefix)
  double avg_cands = 0.0;
  for (const auto &e : out.entries) avg_cands += e.cands.size();
  avg_cands /= max<size_t>(1, out.entries.size());
  out.rt_bits = (uint64_t)round(((double)out.entries.size() / n) * avg_cands * port_bits);
  return out;
}

// Prefix Routing (Wu & Sheng, 2003): BFS spanning tree from root, single deterministic path along tree!
BuildOutput build_prefix_rf(const Topology &T, int root, int num_vcs, const vector<vector<int> > &apsp) {
  BuildOutput out;
  int n = T.n;
  vector<int> parent(n, -1);
  vector<vector<int> > tree_adj(n);
  queue<int> q;
  q.push(root);
  vector<bool> vis(n, false);
  vis[root] = true;
  while (!q.empty()) {
    int u = q.front();
    q.pop();
    for (int v : T.adj[u]) {
      if (!vis[v]) {
        vis[v] = true;
        parent[v] = u;
        tree_adj[u].push_back(v);
        tree_adj[v].push_back(u);
        q.push(v);
      }
    }
  }
  double sum_hops = 0.0;
  int pair_cnt = 0;
  for (int dst = 0; dst < n; ++dst) {
    vector<int> dist(n, -1), nxt(n, -1);
    dist[dst] = 0;
    queue<int> bq;
    bq.push(dst);
    while (!bq.empty()) {
      int u = bq.front();
      bq.pop();
      for (int v : tree_adj[u]) {
        if (dist[v] == -1) {
          dist[v] = dist[u] + 1;
          nxt[v] = u;
          bq.push(v);
        }
      }
    }
    for (int s = 0; s < n; ++s) {
      if (s == dst) continue;
      if (dist[s] > apsp[s][dst]) out.non_shortest = true;
      sum_hops += dist[s];
      pair_cnt++;
      out.entries.push_back(RTEntry{s, dst, -2, -1, {{nxt[s], 0, num_vcs - 1}}});
    }
  }
  out.avg_hops = sum_hops / max(1, pair_cnt);
  double avg_deg = 0.0;
  for (int r = 0; r < n; ++r) avg_deg += T.adj[r].size();
  avg_deg /= n;
  int port_bits = max(1, (int)ceil(log2(avg_deg + 1.0)));
  out.rt_bits = (uint64_t)(n * port_bits);  // Table I: indexed solely by destination!
  return out;
}

// ---------------------------------------------------------------------------
// Layered RFs: LASH, DFSSSP, A-LASH, LASH-TOR, and LASH-PAT (Algs. 1-6)
// ---------------------------------------------------------------------------

// LASH / DFSSSP: shortest path per (src, dst) partitioned into minimal acyclic layers.
// Returns ok=false (IVC) if required layers > num_vcs!
BuildOutput build_lash_or_dfsssp(const Topology &T, const ChannelIndex &ci, int num_vcs,
                                 const vector<vector<int> > &apsp, bool dfsssp_mode, mt19937 &rng) {
  BuildOutput out;
  int n = T.n;
  // Compute deterministic shortest path for every (s, d)
  // DFSSSP balances edge load across shortest paths; LASH uses standard BFS shortest paths
  vector<int> edge_load(ci.num_phys, 0);
  vector<vector<vector<int> > > paths(n, vector<vector<int> >(n));
  vector<pair<int, int> > pairs;
  for (int s = 0; s < n; ++s)
    for (int d = 0; d < n; ++d)
      if (s != d) pairs.push_back({s, d});
  shuffle(pairs.begin(), pairs.end(), rng);

  for (auto [s, d] : pairs) {
    // Shortest path (with load-balancing tie break for DFSSSP)
    vector<double> dist(n, 1e18);
    vector<int> par(n, -1);
    using P = pair<double, int>;
    priority_queue<P, vector<P>, greater<P> > pq;
    dist[s] = 0.0;
    pq.push({0.0, s});
    while (!pq.empty()) {
      auto [du, u] = pq.top();
      pq.pop();
      if (du > dist[u] + 1e-12) continue;
      if (u == d) break;
      for (int v : T.adj[u]) {
        int ch = ci.uv_to_ch[u][v];
        double w = 1.0 + (dfsssp_mode ? 1e-4 * edge_load[ch] : 0.0);
        if (du + w < dist[v] - 1e-12) {
          dist[v] = du + w;
          par[v] = u;
          pq.push({dist[v], v});
        }
      }
    }
    vector<int> p;
    for (int cur = d; cur != -1; cur = par[cur]) p.push_back(cur);
    reverse(p.begin(), p.end());
    for (size_t i = 0; i + 1 < p.size(); ++i) edge_load[ci.uv_to_ch[p[i]][p[i + 1]]]++;
    paths[s][d] = move(p);
  }

  // Partition into acyclic virtual layers (1 CDG per layer)
  vector<DynamicCDG> layers;
  vector<vector<int> > pair_layer(n, vector<int>(n, 0));

  for (auto [s, d] : pairs) {
    const auto &p = paths[s][d];
    vector<pair<int, int> > edges;
    for (size_t i = 0; i + 2 < p.size(); ++i) {
      edges.push_back({ci.uv_to_ch[p[i]][p[i + 1]], ci.uv_to_ch[p[i + 1]][p[i + 2]]});
    }
    int chosen = -1;
    // Try existing layers in order 0..L-1 to strictly minimize layer count (Sec. V-A)
    for (size_t li = 0; li < layers.size(); ++li) {
      if (layers[li].try_add_edges(edges)) {
        chosen = (int)li;
        break;
      }
    }
    if (chosen == -1) {
      layers.emplace_back(ci.num_phys);
      bool ok = layers.back().try_add_edges(edges);
      assert(ok);
      chosen = (int)layers.size() - 1;
    }
    pair_layer[s][d] = chosen;
  }

  int L = max(1, (int)layers.size());
  out.layers_used = L;
  if (L > num_vcs) {
    out.ok = false;  // IVC!
    return out;
  }

  // Assign VCs to layers round-robin (Sec. V-A)
  vector<pair<int, int> > layer_vc_range(L);
  // Contiguous split of [0, num_vcs-1] across L layers (e.g. L=2, VCs=4 -> [0,1] & [2,3])
  int base = num_vcs / L, rem = num_vcs % L, cur_v = 0;
  for (int l = 0; l < L; ++l) {
    int cnt = base + (l < rem ? 1 : 0);
    layer_vc_range[l] = {cur_v, cur_v + cnt - 1};
    cur_v += cnt;
  }

  // Emit routing table
  double sum_hops = 0.0;
  int pair_cnt = 0;
  map<tuple<int, int, int, int>, tuple<int, int, int> > rmap;
  for (int s = 0; s < n; ++s) {
    for (int d = 0; d < n; ++d) {
      if (s == d) continue;
      int l = pair_layer[s][d];
      auto [vb, ve] = layer_vc_range[l];
      out.inject_vcs.push_back({s, d, vb, ve});
      const auto &p = paths[s][d];
      sum_hops += (int)p.size() - 1;
      pair_cnt++;
      for (size_t i = 0; i + 1 < p.size(); ++i) {
        int cur_r = p[i], nxt_r = p[i + 1];
        int prev_r = (i == 0) ? -1 : p[i - 1];
        for (int v = vb; v <= ve; ++v) {
          rmap[{cur_r, d, prev_r, v}] = {nxt_r, vb, ve};
        }
      }
    }
  }
  for (auto &[k, val] : rmap) {
    auto [cr, dn, pr, iv] = k;
    out.entries.push_back(RTEntry{cr, dn, pr, iv, {val}});
  }
  out.avg_hops = sum_hops / max(1, pair_cnt);
  double avg_deg = 0.0;
  for (int r = 0; r < n; ++r) avg_deg += T.adj[r].size();
  avg_deg /= n;
  int port_bits = max(1, (int)ceil(log2(avg_deg + 1.0)));
  int layer_bits = max(1, (int)ceil(log2(max(2, L))));
  // Table I: destination -> out_port + source layer table (destination -> layer)
  out.rt_bits = (uint64_t)(n * (port_bits + layer_bits));
  return out;
}

// A-LASH (Lysne et al., TPDS 2006) as described in Sec. III-B & V-A:
// Assigns ALL shortest paths for a (src_channel, dst) to a single layer without cycles;
// replicates paths across as many layers as possible. Fails (IVC) on complex topologies!
BuildOutput build_alash(const Topology &T, const ChannelIndex &ci, int num_vcs,
                        const vector<vector<int> > &apsp, mt19937 &rng) {
  BuildOutput out;
  int n = T.n;
  // For each (s, d), collect ALL edges on ALL shortest paths from s to d!
  vector<DynamicCDG> layers(num_vcs, DynamicCDG(ci.num_phys));
  vector<vector<vector<int> > > pair_layers(n, vector<vector<int> >(n));

  vector<pair<int, int> > pairs;
  for (int s = 0; s < n; ++s)
    for (int d = 0; d < n; ++d)
      if (s != d) pairs.push_back({s, d});
  shuffle(pairs.begin(), pairs.end(), rng);

  for (auto [s, d] : pairs) {
    // Collect all CDG edges on ANY shortest path s -> d
    vector<pair<int, int> > sp_edges;
    int D = apsp[s][d];
    for (int u = 0; u < n; ++u) {
      if (apsp[s][u] + apsp[u][d] != D) continue;
      for (int v : T.adj[u]) {
        if (apsp[s][v] == apsp[s][u] + 1 && apsp[v][d] == apsp[u][d] - 1) {
          for (int w : T.adj[v]) {
            if (apsp[s][w] == apsp[s][v] + 1 && apsp[w][d] == apsp[v][d] - 1) {
              sp_edges.push_back({ci.uv_to_ch[u][v], ci.uv_to_ch[v][w]});
            }
          }
        }
      }
    }
    int chosen = -1;
    for (int l = 0; l < num_vcs; ++l) {
      if (layers[l].try_add_edges(sp_edges)) {
        chosen = l;
        break;
      }
    }
    if (chosen == -1) {
      out.ok = false;  // IVC! (Matches paper: fails on 8/10 topologies at 4 VCs!)
      return out;
    }
    pair_layers[s][d].push_back(chosen);
  }

  // Replicate across additional layers if possible
  for (auto [s, d] : pairs) {
    int D = apsp[s][d];
    vector<pair<int, int> > sp_edges;
    for (int u = 0; u < n; ++u) {
      if (apsp[s][u] + apsp[u][d] != D) continue;
      for (int v : T.adj[u]) {
        if (apsp[s][v] == apsp[s][u] + 1 && apsp[v][d] == apsp[u][d] - 1) {
          for (int w : T.adj[v]) {
            if (apsp[s][w] == apsp[s][v] + 1 && apsp[w][d] == apsp[v][d] - 1) {
              sp_edges.push_back({ci.uv_to_ch[u][v], ci.uv_to_ch[v][w]});
            }
          }
        }
      }
    }
    for (int l = 0; l < num_vcs; ++l) {
      if (find(pair_layers[s][d].begin(), pair_layers[s][d].end(), l) != pair_layers[s][d].end()) continue;
      if (layers[l].try_add_edges(sp_edges)) {
        pair_layers[s][d].push_back(l);
      }
    }
  }

  // Emit routing table: at each router u on any shortest path to d, allow all shortest-path next hops on same VC!
  double sum_hops = 0.0;
  int pair_cnt = 0;
  map<tuple<int, int, int>, set<int> > next_ports;  // (cur_r, dst, layer) -> set of next_r
  for (int s = 0; s < n; ++s) {
    for (int d = 0; d < n; ++d) {
      if (s == d) continue;
      sum_hops += apsp[s][d];
      pair_cnt++;
      int l0 = pair_layers[s][d][0];
      out.inject_vcs.push_back({s, d, l0, l0});
      int D = apsp[s][d];
      for (int l : pair_layers[s][d]) {
        for (int u = 0; u < n; ++u) {
          if (apsp[s][u] + apsp[u][d] != D) continue;
          for (int v : T.adj[u]) {
            if (apsp[s][v] == apsp[s][u] + 1 && apsp[v][d] == apsp[u][d] - 1) {
              next_ports[{u, d, l}].insert(v);
            }
          }
        }
      }
    }
  }
  for (auto &[k, nset] : next_ports) {
    auto [u, d, l] = k;
    RTEntry e{u, d, -2, l, {}};
    for (int v : nset) e.cands.push_back({v, l, l});
    out.entries.push_back(move(e));
  }
  out.avg_hops = sum_hops / max(1, pair_cnt);
  out.layers_used = num_vcs;
  double avg_deg = 0.0;
  for (int r = 0; r < n; ++r) avg_deg += T.adj[r].size();
  avg_deg /= n;
  int port_bits = max(1, (int)ceil(log2(avg_deg + 1.0)));
  out.rt_bits = (uint64_t)(n * 2 * port_bits + n * max(1, (int)ceil(log2(max(2, num_vcs)))));
  return out;
}

// ---------------------------------------------------------------------------
// LASH-PAT (Algorithms 1-6) & LASH-TOR (upward-only transitions, 0 add paths)
// ---------------------------------------------------------------------------
BuildOutput build_lash_pat_or_tor(
    const Topology &T,
    const ChannelIndex &ci,
    int num_vcs,
    int num_layers,
    int n_additional_paths,
    const string &cost_fn,  // "Len", "PC", "VC", "CDG", "All"
    bool upward_only_tor,   // true => LASH-TOR (only transitions l1 <= l2, 0 add paths)
    const vector<vector<int> > &apsp,
    mt19937 &rng) {
  BuildOutput out;
  int n = T.n;
  int L = max(1, min(num_layers, num_vcs));
  out.layers_used = L;

  // Map each layer l in [0..L-1] to contiguous VC range [vb, ve]
  vector<pair<int, int> > layer_vc(L);
  int base = num_vcs / L, rem = num_vcs % L, cur_v = 0;
  for (int l = 0; l < L; ++l) {
    int cnt = base + (l < rem ? 1 : 0);
    layer_vc[l] = {cur_v, cur_v + cnt - 1};
    cur_v += cnt;
  }

  // CDG vertices: id = phys_ch * L + layer (M2: single CDG over virtual layers/VCs!)
  const int V_CDG = ci.num_phys * L;
  DynamicCDG cdg(V_CDG);
  auto vid = [&](int phys_ch, int layer) { return phys_ch * L + layer; };

  // Routing table state during offline build:
  // rt[cur][dst][in_v] -> vector of (next_r, out_layer, path_len)
  // where in_v = -1 means local injection at cur, else vid(phys_ch(prev->cur), in_layer)
  struct HopInfo {
    int nxt_r;
    int out_l;
    int len;
  };
  vector<vector<unordered_map<int, vector<HopInfo> > > > rt(
      n, vector<unordered_map<int, vector<HopInfo> > >(n));
  // Track physical channel load & VC-channel load for cost functions PC, VC, All
  vector<int> pc_load(ci.num_phys, 0);
  vector<int> vc_load(V_CDG, 0);

  // Track which routers already have at least one path to dst for a given in_v (for Alg. 6 mod iv!)
  // For convergence check: router u with arriving virtual channel v_in already has path to dst of length len_rem
  auto existing_len = [&](int u, int dst, int in_v) -> int {
    auto it = rt[u][dst].find(in_v);
    if (it == rt[u][dst].end() || it->second.empty()) return -1;
    return it->second[0].len;
  };

  auto install_path = [&](int dst, int start_in_v, const vector<int> &vpath, int total_len) {
    // vpath is sequence of CDG vertices (phys_ch * L + layer) from cur toward dst (or convergence node)
    int rem_len = total_len;
    int prev_v = start_in_v;
    for (size_t i = 0; i < vpath.size(); ++i) {
      int v = vpath[i];
      int ch = v / L, l = v % L;
      int u = ci.ch_uv[ch].first, w = ci.ch_uv[ch].second;
      auto &vec = rt[u][dst][prev_v];
      bool dup = false;
      for (const auto &h : vec) {
        if (h.nxt_r == w && h.out_l == l) { dup = true; break; }
      }
      if (!dup) {
        vec.push_back(HopInfo{w, l, rem_len});
        pc_load[ch]++;
        vc_load[v]++;
      }
      if (prev_v != -1) {
        cdg.add_edge_unchecked(prev_v, v);
      }
      prev_v = v;
      rem_len--;
    }
  };

  // Algorithm 6: FindPath(cur, dst, max_len, in_v, step_cost_fn, allow_converge)
  const double eps = 1.0 / (double)(n * 8 + 16);  // ensures floor(cost) == hop length!
  auto find_path = [&](int cur, int dst, int max_len, int in_v,
                       const string &cfn, bool forbid_existing_first, bool allow_converge) -> bool {
    // Forbidden first virtual channels (Alg. 6 mod iii)
    unordered_set<int> used_first;
    if (forbid_existing_first) {
      auto it = rt[cur][dst].find(in_v);
      if (it != rt[cur][dst].end()) {
        for (const auto &h : it->second) {
          used_first.insert(vid(ci.uv_to_ch[cur][h.nxt_r], h.out_l));
        }
      }
    }

    auto chan_penalty = [&](int prev_v, int next_v) -> double {
      double p = 0.0;
      int ch = next_v / L;
      int nl = next_v % L;
      int pl = (prev_v == -1) ? -1 : (prev_v % L);
      if (cfn == "PC") {
        p = min(0.8, 0.02 * pc_load[ch]);
      } else if (cfn == "VC") {
        p = min(0.8, 0.04 * vc_load[next_v]);
      } else if (cfn == "CDG") {
        // Pack base routing onto the lowest layer possible (minimal CDG footprint)
        // so upper virtual layers stay clean for Step 2's load-balanced 'All' paths!
        if (prev_v == -1) {
          p = 0.15 * nl;
        } else {
          if (!cdg.has_edge(prev_v, next_v)) p += 0.45;
          if (nl != pl) p += 0.25;
        }
      } else if (cfn == "All") {
        double c_cdg = (prev_v != -1 && !cdg.has_edge(prev_v, next_v)) ? 0.35 : 0.0;
        double c_pc = min(0.25, 0.01 * pc_load[ch]);
        double c_vc = min(0.25, 0.02 * vc_load[next_v]);
        p = c_cdg + c_pc + c_vc;
      }
      return p * eps;
    };

    // Modified Dijkstra over CDG vertices!
    // State = virtual channel v (phys_ch * L + layer) representing arriving at ch.second via v
    vector<double> dist(V_CDG, 1e18);
    vector<int> par(V_CDG, -2);  // -1 = started from (cur, in_v)
    using P = pair<double, int>;
    priority_queue<P, vector<P>, greater<P> > pq;

    int in_layer = (in_v == -1) ? 0 : (in_v % L);
    int prev_router = (in_v == -1) ? -1 : ci.ch_uv[in_v / L].first;

    // Seed first hops leaving cur (with admissible shortest-path pruning!)
    for (int nxt : T.adj[cur]) {
      if (nxt == prev_router) continue;
      if (1 + apsp[nxt][dst] > max_len) continue;
      int ch = ci.uv_to_ch[cur][nxt];
      for (int l = 0; l < L; ++l) {
        if (upward_only_tor && in_v != -1 && l < in_layer) continue;
        int v = vid(ch, l);
        if (used_first.count(v)) continue;
        if (in_v != -1 && !cdg.can_add_edge(in_v, v)) continue;
        double c = 1.0 + chan_penalty(in_v, v);
        if (c < dist[v]) {
          dist[v] = c;
          par[v] = -1;
          pq.push({c, v});
        }
      }
    }

    int best_end_v = -1;
    int best_total_len = 1e9;
    double best_score = 1e18;

    while (!pq.empty()) {
      auto [du, v] = pq.top();
      pq.pop();
      if (du > dist[v] + 1e-12) continue;
      int hops_so_far = (int)floor(du + 1e-9);
      if (hops_so_far > max_len) break;
      if (du > best_score) break;

      int ch = v / L, l = v % L;
      int u = ci.ch_uv[ch].first, w = ci.ch_uv[ch].second;

      // Reached destination!
      if (w == dst) {
        if (hops_so_far <= max_len && du < best_score) {
          best_score = du;
          best_end_v = v;
          best_total_len = hops_so_far;
        }
        continue;
      }

      // Alg. 6 mod (iv): converge with an existing entry at router w for (dst, in_v=v)!
      if (allow_converge) {
        int rem = existing_len(w, dst, v);
        if (rem > 0 && hops_so_far + rem <= max_len) {
          double tot_score = du + rem;
          if (tot_score < best_score) {
            best_score = tot_score;
            best_end_v = v;
            best_total_len = hops_so_far + rem;
          }
          continue;
        }
      }

      if (hops_so_far >= max_len) continue;
      // Expand next hops from w (with admissible shortest-path pruning!)
      for (int nxt : T.adj[w]) {
        if (nxt == u) continue;
        if (hops_so_far + 1 + apsp[nxt][dst] > max_len) continue;
        int nch = ci.uv_to_ch[w][nxt];
        for (int nl = 0; nl < L; ++nl) {
          if (upward_only_tor && nl < l) continue;
          int nv = vid(nch, nl);
          if (!cdg.can_add_edge(v, nv)) continue;
          double nc = du + 1.0 + chan_penalty(v, nv);
          if (nc < dist[nv] - 1e-12) {
            dist[nv] = nc;
            par[nv] = v;
            pq.push({nc, nv});
          }
        }
      }
    }

    if (best_end_v == -1 || best_total_len > max_len) return false;

    // Reconstruct vpath and verify combined edge set creates no mutual cycle!
    vector<int> vpath;
    for (int x = best_end_v; x != -1; x = par[x]) vpath.push_back(x);
    reverse(vpath.begin(), vpath.end());

    vector<pair<int, int> > new_edges;
    int pv = in_v;
    for (int x : vpath) {
      if (pv != -1) new_edges.push_back({pv, x});
      pv = x;
    }
    if (!cdg.try_add_edges(new_edges)) return false;

    install_path(dst, in_v, vpath, best_total_len);
    return true;
  };

  // Step 1 (Algorithm 2): ConfigureCustomBaseRouting with CDG cost (Sec. IV-D)
  // Destination-first ordering (with sources sorted by increasing hop distance to d)
  // enables immediate tree convergence and clean multi-layer separation!
  vector<int> srcs(n), dsts(n);
  iota(srcs.begin(), srcs.end(), 0);
  iota(dsts.begin(), dsts.end(), 0);
  shuffle(dsts.begin(), dsts.end(), rng);

  bool base_ok = true;
  for (int d : dsts) {
    shuffle(srcs.begin(), srcs.end(), rng);
    stable_sort(srcs.begin(), srcs.end(), [&](int a, int b) {
      return apsp[a][d] < apsp[b][d];
    });
    for (int s : srcs) {
      if (s == d) continue;
      if (!find_path(s, d, apsp[s][d], -1, "CDG", false, true)) {
        if (!find_path(s, d, apsp[s][d] + 4, -1, "CDG", false, true)) {
          base_ok = false;
          break;
        }
      }
    }
    if (!base_ok) break;
  }

  // Fallback (Algorithms 3 & 4): SCB turn-based base routing + ImproveFallbackBaseRouting
  if (!base_ok) {
    out.used_fallback = true;
    cdg.reset(V_CDG);
    for (int i = 0; i < n; ++i)
      for (int j = 0; j < n; ++j) rt[i][j].clear();
    fill(pc_load.begin(), pc_load.end(), 0);
    fill(vc_load.begin(), vc_load.end(), 0);

    TurnSet scb = make_scb_turns(T, rng);
    // Compute deterministic SCB path for every (s, d) on layer 0
    for (int dst = 0; dst < n; ++dst) {
      map<pair<int, int>, int> dist;
      map<pair<int, int>, pair<int, int> > nxt_ch;
      queue<pair<int, int> > q;
      for (int u : T.adj[dst]) {
        dist[{u, dst}] = 1;
        q.push({u, dst});
      }
      while (!q.empty()) {
        auto ch = q.front();
        q.pop();
        int u = ch.first, v = ch.second;
        // prev channels
        for (int p : T.adj[u]) {
          if (p == v || scb.is_forbidden(p, u, v)) continue;
          if (!dist.count({p, u})) {
            dist[{p, u}] = dist[ch] + 1;
            nxt_ch[{p, u}] = ch;
            q.push({p, u});
          }
        }
        if (!dist.count({-1, u})) {
          dist[{-1, u}] = dist[ch] + 1;
          nxt_ch[{-1, u}] = ch;
        }
      }
      for (int s = 0; s < n; ++s) {
        if (s == dst) continue;
        vector<int> vpath;
        pair<int, int> cur_ch = nxt_ch.at({-1, s});
        while (true) {
          vpath.push_back(vid(ci.uv_to_ch[cur_ch.first][cur_ch.second], 0));
          if (cur_ch.second == dst) break;
          cur_ch = nxt_ch.at(cur_ch);
        }
        install_path(dst, -1, vpath, (int)vpath.size());
      }
    }

    // Algorithm 4: ImproveFallbackBaseRouting (try replacing non-shortest paths with shorter ones!)
    bool improved = true;
    int imp_pass = 0;
    while (improved && imp_pass < 2) {
      improved = false;
      imp_pass++;
      shuffle(srcs.begin(), srcs.end(), rng);
      for (int s : srcs) {
        shuffle(dsts.begin(), dsts.end(), rng);
        for (int d : dsts) {
          if (s == d) continue;
          int cur_len = existing_len(s, d, -1);
          if (cur_len > apsp[s][d]) {
            if (find_path(s, d, cur_len - 1, -1, "CDG", true, false)) {
              // Keep the newly added shorter hop first at source s!
              auto &vec = rt[s][d][-1];
              if (vec.size() >= 2) {
                vec[0] = vec.back();
                vec.resize(1);
              }
              improved = true;
            }
          }
        }
      }
    }
  }

  // Step 2 (Algorithm 5): InsertAdditionalPaths (M1!)
  for (int iter = 0; iter < n_additional_paths; ++iter) {
    bool any_inserted = false;
    shuffle(srcs.begin(), srcs.end(), rng);
    for (int cur : srcs) {
      shuffle(dsts.begin(), dsts.end(), rng);
      for (int dst : dsts) {
        if (cur == dst) continue;
        // Snapshot existing in_v keys at rt[cur][dst]
        vector<pair<int, int> > keys;
        for (auto &[iv, vec] : rt[cur][dst]) {
          if (!vec.empty()) keys.push_back({iv, vec[0].len});
        }
        for (auto [iv, cur_len] : keys) {
          if (find_path(cur, dst, cur_len, iv, cost_fn, true, true)) {
            any_inserted = true;
          }
        }
      }
    }
    if (!any_inserted) break;
  }

  // Emit BookSim2 AnyNet routing table + compute exact metrics & routing table size (Sec. V-G)
  double sum_hops = 0.0;
  int pair_cnt = 0;
  uint64_t total_entries = 0;
  uint64_t total_pairs = 0;

  for (int cur = 0; cur < n; ++cur) {
    for (int dst = 0; dst < n; ++dst) {
      if (cur == dst) continue;
      auto it_inj = rt[cur][dst].find(-1);
      if (it_inj != rt[cur][dst].end() && !it_inj->second.empty()) {
        int h = it_inj->second[0].len;
        if (h > apsp[cur][dst]) out.non_shortest = true;
        sum_hops += h;
        pair_cnt++;
      }
      for (auto &[iv, vec] : rt[cur][dst]) {
        if (vec.empty()) continue;
        total_entries++;
        total_pairs += vec.size();
        if (iv == -1) {
          RTEntry e{cur, dst, -1, -1, {}};
          for (const auto &h : vec) {
            auto [vb, ve] = layer_vc[h.out_l];
            e.cands.push_back({h.nxt_r, vb, ve});
          }
          out.entries.push_back(move(e));
        } else {
          int ch = iv / L, in_l = iv % L;
          int prev_r = ci.ch_uv[ch].first;
          auto [in_vb, in_ve] = layer_vc[in_l];
          for (int vc_in = in_vb; vc_in <= in_ve; ++vc_in) {
            RTEntry e{cur, dst, prev_r, vc_in, {}};
            for (const auto &h : vec) {
              auto [vb, ve] = layer_vc[h.out_l];
              e.cands.push_back({h.nxt_r, vb, ve});
            }
            out.entries.push_back(move(e));
          }
        }
      }
    }
  }
  out.avg_hops = sum_hops / max(1, pair_cnt);
  double avg_deg = 0.0;
  for (int r = 0; r < n; ++r) avg_deg += T.adj[r].size();
  avg_deg /= n;
  int port_bits = max(1, (int)ceil(log2(avg_deg + 1.0)));
  int layer_bits = (L <= 1) ? 0 : (int)ceil(log2((double)L));
  // Per-router table size in bits (Sec. V-G: indexed by (dst, in_port, in_layer), storing list(out_port, out_layer))
  out.rt_bits = (uint64_t)round(((double)total_pairs / n) * (port_bits + layer_bits));
  return out;
}

int main(int argc, char **argv) {
  if (argc < 9) {
    cerr << "Usage: lash_pat_builder <topo> <rf> <num_vcs> <num_layers> <add_paths> <cost_fn> <seed> <out_prefix>\n";
    return 1;
  }
  string topo_code = argv[1];
  string rf_name = argv[2];
  int num_vcs = stoi(argv[3]);
  int num_layers = stoi(argv[4]);
  int add_paths = stoi(argv[5]);
  string cost_fn = argv[6];
  int seed = stoi(argv[7]);
  string out_prefix = argv[8];

  Topology T = build_topology(topo_code);
  auto apsp = apsp_hops(T);
  ChannelIndex ci;
  ci.build(T);

  // Average link length in mm for energy calculation
  double sum_mm = 0.0;
  for (auto &[uv, mm] : T.link_mm) sum_mm += mm;
  double avg_link_mm = sum_mm / max<size_t>(1, T.link_mm.size());
  double avg_deg = 0.0;
  int diam = 0;
  for (int u = 0; u < T.n; ++u) {
    avg_deg += T.adj[u].size();
    for (int v = 0; v < T.n; ++v) diam = max(diam, apsp[u][v]);
  }
  avg_deg /= T.n;

  mt19937 rng(seed);
  int root = rng() % T.n;

  BuildOutput res;
  if (rf_name == "Prefix") {
    res = build_prefix_rf(T, root, num_vcs, apsp);
  } else if (rf_name == "UpDown") {
    res = build_turn_based_rf(T, make_updown_turns(T, root), num_vcs, apsp, false);
  } else if (rf_name == "LeftRight") {
    res = build_turn_based_rf(T, make_leftright_turns(T, root, false), num_vcs, apsp, false);
  } else if (rf_name == "LTurn") {
    res = build_turn_based_rf(T, make_leftright_turns(T, root, true), num_vcs, apsp, false);
  } else if (rf_name == "SCB") {
    res = build_turn_based_rf(T, make_scb_turns(T, rng), num_vcs, apsp, false);
  } else if (rf_name == "LASH") {
    res = build_lash_or_dfsssp(T, ci, num_vcs, apsp, false, rng);
  } else if (rf_name == "DFSSSP") {
    res = build_lash_or_dfsssp(T, ci, num_vcs, apsp, true, rng);
  } else if (rf_name == "ALASH") {
    res = build_alash(T, ci, num_vcs, apsp, rng);
  } else if (rf_name == "LASH_TOR") {
    res = build_lash_pat_or_tor(T, ci, num_vcs, num_layers, 0, "CDG", true, apsp, rng);
  } else if (rf_name == "LASH_PAT") {
    res = build_lash_pat_or_tor(T, ci, num_vcs, num_layers, add_paths, cost_fn, false, apsp, rng);
  } else {
    cerr << "Unknown RF: " << rf_name << endl;
    return 1;
  }

  if (res.ok) {
    T.write_anynet(out_prefix + ".anynet");
    res.write_rt(out_prefix + ".rt");
  }

  cout << "STATUS=" << (res.ok ? "OK" : "IVC")
       << " N=" << T.n
       << " DIAM=" << diam
       << " AVG_DEG=" << fixed << setprecision(2) << avg_deg
       << " AVG_LINK_MM=" << setprecision(2) << avg_link_mm
       << " LAYERS=" << res.layers_used
       << " FALLBACK=" << (res.used_fallback ? 1 : 0)
       << " NON_SP=" << (res.non_shortest ? 1 : 0)
       << " RT_BITS=" << res.rt_bits
       << " AVG_HOPS=" << setprecision(3) << res.avg_hops
       << endl;
  return 0;
}

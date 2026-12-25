/// Deterministic reading-order resolver built on a directed precedence graph
/// with cycle detection and stable topological sorting.
library;

import '../../models/layout/layout_models.dart';

class ReadingOrderResult {
  final List<LayoutRegion> orderedRegions;
  final List<String> readingOrderIds;
  final int brokenCycles;

  const ReadingOrderResult({
    required this.orderedRegions,
    required this.readingOrderIds,
    required this.brokenCycles,
  });
}

class ReadingOrderResolver {
  static ReadingOrderResult resolve(List<LayoutRegion> regions) {
    if (regions.length <= 1) {
      final out = [
        for (var i = 0; i < regions.length; i++)
          regions[i].copyWith(readingOrder: i),
      ];
      return ReadingOrderResult(
        orderedRegions: out,
        readingOrderIds: [for (final r in out) r.id],
        brokenCycles: 0,
      );
    }

    final n = regions.length;
    final adj = List.generate(n, (_) => <int>{});
    final inDeg = List<int>.filled(n, 0);

    for (var i = 0; i < n; i++) {
      for (var j = i + 1; j < n; j++) {
        final a = regions[i].bbox;
        final b = regions[j].bbox;
        final vOv = a.verticalOverlap(b);
        final minH = a.height < b.height ? a.height : b.height;

        if (minH > 0 && vOv / minH >= 0.40) {
          // Side-by-side regions (e.g. independent footer groups): left before right.
          if (a.left <= b.left) {
            if (adj[i].add(j)) inDeg[j]++;
          } else {
            if (adj[j].add(i)) inDeg[i]++;
          }
        } else {
          // Vertically ordered regions: top before bottom.
          if (a.top <= b.top) {
            if (adj[i].add(j)) inDeg[j]++;
          } else {
            if (adj[j].add(i)) inDeg[i]++;
          }
        }
      }
    }

    int compareNodes(int i, int j) {
      final a = regions[i].bbox;
      final b = regions[j].bbox;
      final yCmp = a.top.compareTo(b.top);
      if (yCmp != 0) return yCmp;
      final xCmp = a.left.compareTo(b.left);
      if (xCmp != 0) return xCmp;
      return regions[i].id.compareTo(regions[j].id);
    }

    // Kahn's topological sort with deterministic geometric tie-breaking.
    final ready = <int>[
      for (var i = 0; i < n; i++)
        if (inDeg[i] == 0) i,
    ]..sort(compareNodes);

    final order = <int>[];
    final visited = List<bool>.filled(n, false);
    var brokenCycles = 0;

    while (order.length < n) {
      if (ready.isEmpty) {
        // Cycle detected: break deterministically by picking the remaining
        // topmost-leftmost unvisited region.
        brokenCycles++;
        final remaining = [
          for (var i = 0; i < n; i++)
            if (!visited[i]) i,
        ]..sort(compareNodes);
        ready.add(remaining.first);
      }
      final u = ready.removeAt(0);
      if (visited[u]) continue;
      visited[u] = true;
      order.add(u);
      for (final v in adj[u]) {
        if (visited[v]) continue;
        inDeg[v]--;
        if (inDeg[v] <= 0) {
          ready.add(v);
        }
      }
      ready.sort(compareNodes);
    }

    final orderedRegions = <LayoutRegion>[];
    for (var rank = 0; rank < order.length; rank++) {
      orderedRegions.add(regions[order[rank]].copyWith(readingOrder: rank));
    }

    return ReadingOrderResult(
      orderedRegions: orderedRegions,
      readingOrderIds: [for (final r in orderedRegions) r.id],
      brokenCycles: brokenCycles,
    );
  }
}

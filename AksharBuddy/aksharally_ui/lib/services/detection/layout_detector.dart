/// Optional learned visual layout detector abstraction (Phase 3 Stage N).
///
/// ML Kit remains the sole text recognizer. A [LayoutDetector] provides only
/// visual region proposals; if unavailable, uninitialized, timed out, or empty,
/// the pipeline automatically falls back to the optimized geometry engine
/// without losing any ML Kit words.
library;

import '../../models/layout/layout_models.dart';

class LayoutImage {
  final String path;
  final int width;
  final int height;
  const LayoutImage({
    required this.path,
    required this.width,
    required this.height,
  });
}

class VisualRegion {
  final String id;
  final String label;
  final LayoutBox normalizedBox;
  final double confidence;

  const VisualRegion({
    required this.id,
    required this.label,
    required this.normalizedBox,
    required this.confidence,
  });

  bool get isValid =>
      normalizedBox.isValid &&
      normalizedBox.width > 0 &&
      normalizedBox.height > 0 &&
      confidence.isFinite &&
      confidence >= 0.0 &&
      confidence <= 1.0;
}

abstract interface class LayoutDetector {
  String get modelVersion;
  bool get isAvailable;
  Future<void> initialize();
  Future<List<VisualRegion>> detect(LayoutImage image);
  Future<void> dispose();
}

/// Default no-op detector used when no learned model is bundled or enabled.
class GeometryOnlyLayoutDetector implements LayoutDetector {
  const GeometryOnlyLayoutDetector();

  @override
  String get modelVersion => 'none (geometry_optimized)';

  @override
  bool get isAvailable => false;

  @override
  Future<void> initialize() async {}

  @override
  Future<List<VisualRegion>> detect(LayoutImage image) async => const [];

  @override
  Future<void> dispose() async {}
}

/// Centralized, documented, scale-invariant parameters and feature flag for
/// AksharBuddy's Phase 2 Generalized Layout Reconstruction Engine.
///
/// Every threshold is expressed relative to local/page typography (median line
/// height or normalized page width) — zero absolute pixel assumptions and zero
/// document-template constants.
library;

class LayoutConfig {
  /// Compile-time feature flag:
  ///   `--dart-define=LAYOUT_ENGINE=geometry_optimized` (default, Phase 3)
  ///   `--dart-define=LAYOUT_ENGINE=generalized_v2` (Phase 2 alias)
  ///   `--dart-define=LAYOUT_ENGINE=hybrid_v3` (optional LayoutDetector + geometry fallback)
  ///   `--dart-define=LAYOUT_ENGINE=legacy` (Phase 1 baseline)
  static const String configuredLayoutEngine = String.fromEnvironment(
    'LAYOUT_ENGINE',
    defaultValue: 'geometry_optimized',
  );

  static String? debugLayoutEngineOverride;

  static String get activeLayoutEngine =>
      (debugLayoutEngineOverride ?? configuredLayoutEngine)
          .trim()
          .toLowerCase();

  static bool get useGeneralizedV2 => activeLayoutEngine != 'legacy';
  static bool get useHybridDetector => activeLayoutEngine == 'hybrid_v3';

  /// Minimum skew angle (degrees) before deskew rotation is applied.
  final double minDeskewAngleDegrees;

  /// Vertical centre tolerance (in multiples of median word height) for
  /// grouping words onto the same physical text line.
  final double sameLineVerticalTolerance;

  /// Maximum horizontal gap (in multiples of median word height) before two
  /// words on the same row are considered separate cells or columns.
  final double maxInlineWordGapFactor;

  /// Minimum vertical gutter width (in multiples of median line height) to
  /// split adjacent columns or side-by-side groups.
  final double minColumnGutterFactor;

  /// Minimum horizontal whitespace gap (in multiples of median line height) to
  /// split distinct vertical bands / paragraphs.
  final double minParagraphGapFactor;

  /// Relative line height ratio above median line height to consider a line
  /// heading-scale evidence (never sole criterion).
  final double headingHeightRatio;

  /// Tolerance (in normalized page width) for clustering repeated left/center
  /// column anchors during grid reconstruction.
  final double gridAnchorToleranceNorm;

  /// Minimum rows required for grid evidence (supports 2-row tables!).
  final int minGridRows;

  /// Minimum columns required for grid evidence.
  final int minGridCols;

  /// Center alignment tolerance (normalized page width from page midpoint).
  final double centerAlignmentToleranceNorm;

  const LayoutConfig({
    this.minDeskewAngleDegrees = 1.5,
    this.sameLineVerticalTolerance = 0.55,
    this.maxInlineWordGapFactor = 2.2,
    this.minColumnGutterFactor = 1.4,
    this.minParagraphGapFactor = 1.35,
    this.headingHeightRatio = 1.25,
    this.gridAnchorToleranceNorm = 0.045,
    this.minGridRows = 2,
    this.minGridCols = 2,
    this.centerAlignmentToleranceNorm = 0.08,
  });
}

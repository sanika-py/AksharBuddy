class OcrMetadata {
  final String provider;
  final String engine;
  final bool fallbackUsed;
  final List<String> warnings;
  final int cloudPages;
  final int localPages;
  final int nativePages;
  final List<int> blankPages;
  final List<int> failedPageNumbers;

  const OcrMetadata({
    this.provider = 'local',
    this.engine = 'tesseract',
    this.fallbackUsed = false,
    this.warnings = const [],
    this.cloudPages = 0,
    this.localPages = 0,
    this.nativePages = 0,
    this.blankPages = const [],
    this.failedPageNumbers = const [],
  });

  bool get hasNotice => fallbackUsed || warnings.isNotEmpty;

  factory OcrMetadata.fromJson(Map<String, dynamic> json) {
    List<int> intList(dynamic raw) {
      if (raw is! List) return const [];
      return raw.whereType<num>().map((e) => e.toInt()).toList();
    }

    List<String> stringList(dynamic raw) {
      if (raw is! List) return const [];
      return raw
          .whereType<String>()
          .map((e) => e.trim())
          .where((e) => e.isNotEmpty)
          .toList();
    }

    return OcrMetadata(
      provider: json['provider'] as String? ?? 'local',
      engine: json['engine'] as String? ?? 'tesseract',
      fallbackUsed: json['fallbackUsed'] == true,
      warnings: stringList(json['warnings']),
      cloudPages: (json['cloudPages'] as num?)?.toInt() ?? 0,
      localPages: (json['localPages'] as num?)?.toInt() ?? 0,
      nativePages: (json['nativePages'] as num?)?.toInt() ?? 0,
      blankPages: intList(json['blankPages']),
      failedPageNumbers: intList(json['failedPageNumbers']),
    );
  }
}

class FormatResult {
  final String processedText;
  final String profile;
  final double fontSize;
  final double lineHeight;
  final double letterSpacing;
  final double wordSpacing;
  final double paragraphSpacing;
  final String recommendedFont;
  final String sourceType;

  /// Raw extracted text before dyslexia formatting.
  /// Nullable: older backend responses or edge cases may not include it.
  /// Use [rawText] to access with a safe fallback.
  final String? originalText;

  /// Optional structure-aware OCR model for tables, menus, and columns.
  /// Kept nullable so older backend responses remain fully compatible.
  final Map<String, dynamic>? structuredContent;

  /// Optional non-secret OCR execution metadata (provider, fallback, warnings).
  /// Kept nullable so older backend responses decode without changes.
  final OcrMetadata? ocrMetadata;

  /// Optional template-independent on-device recognition geometry (page,
  /// rawBlocks, blocks, lines, words, stable IDs, original & normalized boxes).
  /// Kept separate from display formatting and never sent to simplification APIs.
  final Map<String, dynamic>? ocrGeometry;

  /// Returns the raw OCR/extracted text if available, otherwise falls back
  /// to [processedText]. Use this as the input to local model simplification
  /// so the pipeline is OCR → Simplify → Format rather than
  /// OCR → Format → Simplify.
  String get rawText => originalText ?? processedText;

  const FormatResult({
    required this.processedText,
    required this.profile,
    required this.fontSize,
    required this.lineHeight,
    required this.letterSpacing,
    required this.wordSpacing,
    required this.paragraphSpacing,
    required this.recommendedFont,
    this.sourceType = 'unknown',
    this.originalText,
    this.structuredContent,
    this.ocrMetadata,
    this.ocrGeometry,
  });

  factory FormatResult.fromJson(Map<String, dynamic> json) {
    final rawMeta = json['ocrMetadata'];
    final rawGeom = json['ocrGeometry'];
    return FormatResult(
      processedText: json['processedText'] as String,
      profile: json['profile'] as String,
      fontSize: (json['fontSize'] as num).toDouble(),
      lineHeight: (json['lineHeight'] as num).toDouble(),
      letterSpacing: (json['letterSpacing'] as num).toDouble(),
      wordSpacing: (json['wordSpacing'] as num).toDouble(),
      paragraphSpacing: (json['paragraphSpacing'] as num).toDouble(),
      recommendedFont: json['recommendedFont'] as String,
      sourceType: json['sourceType'] as String? ?? 'unknown',
      originalText: json['originalText'] as String?,
      structuredContent: json['structuredContent'] is Map
          ? Map<String, dynamic>.from(json['structuredContent'] as Map)
          : null,
      ocrMetadata: rawMeta is Map
          ? OcrMetadata.fromJson(Map<String, dynamic>.from(rawMeta))
          : null,
      ocrGeometry: rawGeom is Map
          ? Map<String, dynamic>.from(rawGeom)
          : null,
    );
  }

  FormatResult copyWith({
    String? processedText,
    String? originalText,
    Map<String, dynamic>? structuredContent,
    bool clearStructuredContent = false,
    OcrMetadata? ocrMetadata,
    Map<String, dynamic>? ocrGeometry,
    bool clearOcrGeometry = false,
  }) {
    return FormatResult(
      processedText: processedText ?? this.processedText,
      profile: profile,
      fontSize: fontSize,
      lineHeight: lineHeight,
      letterSpacing: letterSpacing,
      wordSpacing: wordSpacing,
      paragraphSpacing: paragraphSpacing,
      recommendedFont: recommendedFont,
      sourceType: sourceType,
      originalText: originalText ?? this.originalText,
      structuredContent: clearStructuredContent
          ? null
          : (structuredContent ?? this.structuredContent),
      ocrMetadata: ocrMetadata ?? this.ocrMetadata,
      ocrGeometry: clearOcrGeometry ? null : (ocrGeometry ?? this.ocrGeometry),
    );
  }
}

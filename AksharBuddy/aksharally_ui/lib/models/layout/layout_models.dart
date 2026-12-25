/// Universal, versioned, template-independent document layout data model
/// (schemaVersion: 2).
///
/// Pure Dart (zero Flutter imports) so every model serializes cleanly and is
/// directly unit-testable. Separates immutable source recognition words from
/// reconstructed lines, regions, tables, spatial edges, and diagnostics.
library;

import 'dart:math' as math;

class LayoutBox {
  final double left;
  final double top;
  final double right;
  final double bottom;

  const LayoutBox(this.left, this.top, this.right, this.bottom);

  double get width => math.max(0.0, right - left);
  double get height => math.max(0.0, bottom - top);
  double get cx => (left + right) / 2.0;
  double get cy => (top + bottom) / 2.0;
  double get area => width * height;

  bool get isValid =>
      left.isFinite &&
      top.isFinite &&
      right.isFinite &&
      bottom.isFinite &&
      right >= left &&
      bottom >= top;

  LayoutBox union(LayoutBox other) => LayoutBox(
    math.min(left, other.left),
    math.min(top, other.top),
    math.max(right, other.right),
    math.max(bottom, other.bottom),
  );

  double horizontalOverlap(LayoutBox other) =>
      math.max(0.0, math.min(right, other.right) - math.max(left, other.left));

  double verticalOverlap(LayoutBox other) =>
      math.max(0.0, math.min(bottom, other.bottom) - math.max(top, other.top));

  double iou(LayoutBox other) {
    final inter = horizontalOverlap(other) * verticalOverlap(other);
    if (inter <= 0) return 0.0;
    final denom = area + other.area - inter;
    return denom <= 0 ? 0.0 : inter / denom;
  }

  List<double> toList() => [left, top, right, bottom];

  Map<String, double> toMap() => {
    'left': left,
    'top': top,
    'right': right,
    'bottom': bottom,
  };

  factory LayoutBox.fromDynamic(dynamic raw) {
    if (raw is List && raw.length >= 4) {
      return LayoutBox(
        (raw[0] as num).toDouble(),
        (raw[1] as num).toDouble(),
        (raw[2] as num).toDouble(),
        (raw[3] as num).toDouble(),
      );
    }
    if (raw is Map) {
      return LayoutBox(
        (raw['left'] as num? ?? 0).toDouble(),
        (raw['top'] as num? ?? 0).toDouble(),
        (raw['right'] as num? ?? 0).toDouble(),
        (raw['bottom'] as num? ?? 0).toDouble(),
      );
    }
    return const LayoutBox(0, 0, 0, 0);
  }

  static LayoutBox unionAll(Iterable<LayoutBox> boxes) {
    var l = double.infinity, t = double.infinity;
    var r = -double.infinity, b = -double.infinity;
    var any = false;
    for (final box in boxes) {
      any = true;
      l = math.min(l, box.left);
      t = math.min(t, box.top);
      r = math.max(r, box.right);
      b = math.max(b, box.bottom);
    }
    return any ? LayoutBox(l, t, r, b) : const LayoutBox(0, 0, 0, 0);
  }
}

class LayoutWord {
  final String id;
  final String text;
  final String originalText;
  final LayoutBox pixelBox;
  final LayoutBox normalizedBox;
  final List<List<double>> corners;
  final double? angle;
  final double? confidence;
  final String engine;
  final String sourceBlockId;
  final String sourceLineId;
  final int sourceSequence;
  final bool suspect;

  const LayoutWord({
    required this.id,
    required this.text,
    required this.originalText,
    required this.pixelBox,
    required this.normalizedBox,
    this.corners = const [],
    this.angle,
    this.confidence,
    this.engine = 'google_mlkit',
    this.sourceBlockId = '',
    this.sourceLineId = '',
    this.sourceSequence = 0,
    this.suspect = false,
  });

  LayoutWord copyWith({String? text}) => LayoutWord(
    id: id,
    text: text ?? this.text,
    originalText: originalText,
    pixelBox: pixelBox,
    normalizedBox: normalizedBox,
    corners: corners,
    angle: angle,
    confidence: confidence,
    engine: engine,
    sourceBlockId: sourceBlockId,
    sourceLineId: sourceLineId,
    sourceSequence: sourceSequence,
    suspect: suspect,
  );

  Map<String, dynamic> toJson() => {
    'id': id,
    'text': text,
    'originalText': originalText,
    'pixelBox': pixelBox.toList(),
    'bbox': normalizedBox.toList(),
    'corners': corners,
    'angle': angle,
    'confidence': confidence,
    'engine': engine,
    'sourceBlockId': sourceBlockId,
    'sourceLineId': sourceLineId,
    'sourceSequence': sourceSequence,
    'suspect': suspect,
  };

  factory LayoutWord.fromJson(Map<String, dynamic> j) => LayoutWord(
    id: j['id'] as String,
    text: j['text'] as String,
    originalText: j['originalText'] as String? ?? j['text'] as String,
    pixelBox: LayoutBox.fromDynamic(j['pixelBox']),
    normalizedBox: LayoutBox.fromDynamic(j['bbox']),
    corners:
        (j['corners'] as List?)
            ?.whereType<List>()
            .map((p) => p.map((v) => (v as num).toDouble()).toList())
            .toList() ??
        const [],
    angle: (j['angle'] as num?)?.toDouble(),
    confidence: (j['confidence'] as num?)?.toDouble(),
    engine: j['engine'] as String? ?? 'google_mlkit',
    sourceBlockId: j['sourceBlockId'] as String? ?? '',
    sourceLineId: j['sourceLineId'] as String? ?? '',
    sourceSequence: (j['sourceSequence'] as num?)?.toInt() ?? 0,
    suspect: j['suspect'] == true,
  );
}

class LayoutLine {
  final String id;
  final String text;
  final LayoutBox pixelBox;
  final LayoutBox normalizedBox;
  final List<String> wordIds;
  final double baselineY;
  final double? confidence;
  final String engine;
  final String sourceBlockId;

  const LayoutLine({
    required this.id,
    required this.text,
    required this.pixelBox,
    required this.normalizedBox,
    required this.wordIds,
    required this.baselineY,
    this.confidence,
    this.engine = 'google_mlkit',
    this.sourceBlockId = '',
  });

  Map<String, dynamic> toJson() => {
    'id': id,
    'text': text,
    'pixelBox': pixelBox.toList(),
    'bbox': normalizedBox.toList(),
    'wordIds': wordIds,
    'baselineY': baselineY,
    'confidence': confidence,
    'engine': engine,
    'sourceBlockId': sourceBlockId,
  };

  factory LayoutLine.fromJson(Map<String, dynamic> j) => LayoutLine(
    id: j['id'] as String,
    text: j['text'] as String,
    pixelBox: LayoutBox.fromDynamic(j['pixelBox']),
    normalizedBox: LayoutBox.fromDynamic(j['bbox']),
    wordIds: (j['wordIds'] as List).cast<String>(),
    baselineY: (j['baselineY'] as num).toDouble(),
    confidence: (j['confidence'] as num?)?.toDouble(),
    engine: j['engine'] as String? ?? 'google_mlkit',
    sourceBlockId: j['sourceBlockId'] as String? ?? '',
  );
}

enum SpatialRelationType {
  leftOf,
  rightOf,
  above,
  below,
  sameBaseline,
  sameLine,
  sameColumn,
  horizontallyAligned,
  verticallyAligned,
  adjacentTo,
  separatedByWhitespace,
  potentialLabelValue,
  potentialGridCell,
  potentialGroupMember,
}

class LayoutEdge {
  final String fromId;
  final String toId;
  final SpatialRelationType type;
  final double strength;

  const LayoutEdge({
    required this.fromId,
    required this.toId,
    required this.type,
    required this.strength,
  });

  Map<String, dynamic> toJson() => {
    'from': fromId,
    'to': toId,
    'type': type.name,
    'strength': strength,
  };

  factory LayoutEdge.fromJson(Map<String, dynamic> j) => LayoutEdge(
    fromId: j['from'] as String,
    toId: j['to'] as String,
    type: SpatialRelationType.values.firstWhere(
      (e) => e.name == j['type'],
      orElse: () => SpatialRelationType.adjacentTo,
    ),
    strength: (j['strength'] as num).toDouble(),
  );
}

class LayoutTableCell {
  final int row;
  final int col;
  final int rowSpan;
  final int colSpan;
  final String text;
  final List<String> wordIds;
  final bool isEmpty;

  const LayoutTableCell({
    required this.row,
    required this.col,
    this.rowSpan = 1,
    this.colSpan = 1,
    required this.text,
    this.wordIds = const [],
    bool? isEmpty,
  }) : isEmpty = isEmpty ?? text == '';

  Map<String, dynamic> toJson() => {
    'row': row,
    'col': col,
    'rowSpan': rowSpan,
    'colSpan': colSpan,
    'text': text,
    'wordIds': wordIds,
    'isEmpty': isEmpty,
  };

  factory LayoutTableCell.fromJson(Map<String, dynamic> j) => LayoutTableCell(
    row: (j['row'] as num).toInt(),
    col: (j['col'] as num).toInt(),
    rowSpan: (j['rowSpan'] as num?)?.toInt() ?? 1,
    colSpan: (j['colSpan'] as num?)?.toInt() ?? 1,
    text: j['text'] as String? ?? '',
    wordIds: (j['wordIds'] as List?)?.cast<String>() ?? const [],
    isEmpty: j['isEmpty'] as bool?,
  );
}

class LayoutTable {
  final int rowCount;
  final int colCount;
  final List<String> headers;
  final List<List<String>> rows;
  final List<LayoutTableCell> cells;
  final List<double> columnAnchors;

  const LayoutTable({
    required this.rowCount,
    required this.colCount,
    required this.headers,
    required this.rows,
    required this.cells,
    this.columnAnchors = const [],
  });

  Map<String, dynamic> toJson() => {
    'rowCount': rowCount,
    'colCount': colCount,
    'headers': headers,
    'rows': rows,
    'cells': [for (final c in cells) c.toJson()],
    'columnAnchors': columnAnchors,
  };

  factory LayoutTable.fromJson(Map<String, dynamic> j) => LayoutTable(
    rowCount: (j['rowCount'] as num).toInt(),
    colCount: (j['colCount'] as num).toInt(),
    headers: (j['headers'] as List).cast<String>(),
    rows: (j['rows'] as List)
        .map((r) => (r as List).map((v) => v.toString()).toList())
        .toList(),
    cells: (j['cells'] as List)
        .map((c) => LayoutTableCell.fromJson(Map<String, dynamic>.from(c as Map)))
        .toList(),
    columnAnchors:
        (j['columnAnchors'] as List?)
            ?.map((v) => (v as num).toDouble())
            .toList() ??
        const [],
  );
}

enum RegionType {
  heading,
  subheading,
  paragraph,
  centeredGroup,
  column,
  table,
  keyValueGroup,
  list,
  footerGroup,
  unknown,
}

enum TextAlignmentHint { left, center, right, justified, unknown }

class LayoutRegion {
  final String id;
  final RegionType type;
  final String text;
  final LayoutBox bbox;
  final TextAlignmentHint alignment;
  final int readingOrder;
  final List<String> wordIds;
  final List<String> lineIds;
  final List<LayoutRegion> children;
  final LayoutTable? table;
  final List<Map<String, String>>? keyValues;
  final String source;
  final bool uncertain;

  const LayoutRegion({
    required this.id,
    required this.type,
    required this.text,
    required this.bbox,
    this.alignment = TextAlignmentHint.left,
    required this.readingOrder,
    required this.wordIds,
    this.lineIds = const [],
    this.children = const [],
    this.table,
    this.keyValues,
    this.source = 'google_mlkit',
    this.uncertain = false,
  });

  LayoutRegion copyWith({
    String? text,
    int? readingOrder,
    List<String>? wordIds,
    List<LayoutRegion>? children,
    LayoutTable? table,
    List<Map<String, String>>? keyValues,
    bool? uncertain,
  }) => LayoutRegion(
    id: id,
    type: type,
    text: text ?? this.text,
    bbox: bbox,
    alignment: alignment,
    readingOrder: readingOrder ?? this.readingOrder,
    wordIds: wordIds ?? this.wordIds,
    lineIds: lineIds,
    children: children ?? this.children,
    table: table ?? this.table,
    keyValues: keyValues ?? this.keyValues,
    source: source,
    uncertain: uncertain ?? this.uncertain,
  );

  Map<String, dynamic> toJson() => {
    'id': id,
    'type': type.name,
    'text': text,
    'bbox': bbox.toList(),
    'alignment': alignment.name,
    'readingOrder': readingOrder,
    'wordIds': wordIds,
    'lineIds': lineIds,
    'children': [for (final c in children) c.toJson()],
    if (table != null) 'table': table!.toJson(),
    if (keyValues != null) 'keyValues': keyValues,
    'source': source,
    'uncertain': uncertain,
  };

  factory LayoutRegion.fromJson(Map<String, dynamic> j) => LayoutRegion(
    id: j['id'] as String,
    type: RegionType.values.firstWhere(
      (t) => t.name == j['type'],
      orElse: () => RegionType.unknown,
    ),
    text: j['text'] as String,
    bbox: LayoutBox.fromDynamic(j['bbox']),
    alignment: TextAlignmentHint.values.firstWhere(
      (a) => a.name == j['alignment'],
      orElse: () => TextAlignmentHint.unknown,
    ),
    readingOrder: (j['readingOrder'] as num).toInt(),
    wordIds: (j['wordIds'] as List).cast<String>(),
    lineIds: (j['lineIds'] as List?)?.cast<String>() ?? const [],
    children:
        (j['children'] as List?)
            ?.map((c) => LayoutRegion.fromJson(Map<String, dynamic>.from(c as Map)))
            .toList() ??
        const [],
    table: j['table'] is Map
        ? LayoutTable.fromJson(Map<String, dynamic>.from(j['table'] as Map))
        : null,
    keyValues: (j['keyValues'] as List?)
        ?.map((kv) => Map<String, String>.from(kv as Map))
        .toList(),
    source: j['source'] as String? ?? 'google_mlkit',
    uncertain: j['uncertain'] == true,
  );
}

class LayoutDiagnostics {
  final String engineVersion;
  final String selectedHypothesis;
  final int totalSourceWords;
  final int assignedWords;
  final int missingWords;
  final int duplicateWordAssignments;
  final int brokenGraphCycles;
  final double estimatedSkewDegrees;
  final double reconstructionMs;
  final bool fallbackUsed;
  final String? fallbackReason;
  final List<String> validationWarnings;

  const LayoutDiagnostics({
    this.engineVersion = 'generalized_v2',
    required this.selectedHypothesis,
    required this.totalSourceWords,
    required this.assignedWords,
    required this.missingWords,
    required this.duplicateWordAssignments,
    this.brokenGraphCycles = 0,
    this.estimatedSkewDegrees = 0.0,
    this.reconstructionMs = 0.0,
    this.fallbackUsed = false,
    this.fallbackReason,
    this.validationWarnings = const [],
  });

  bool get wordConservationValid =>
      missingWords == 0 && duplicateWordAssignments == 0;

  Map<String, dynamic> toJson() => {
    'engineVersion': engineVersion,
    'selectedHypothesis': selectedHypothesis,
    'totalSourceWords': totalSourceWords,
    'assignedWords': assignedWords,
    'missingWords': missingWords,
    'duplicateWordAssignments': duplicateWordAssignments,
    'brokenGraphCycles': brokenGraphCycles,
    'estimatedSkewDegrees': estimatedSkewDegrees,
    'reconstructionMs': reconstructionMs,
    'fallbackUsed': fallbackUsed,
    if (fallbackReason != null) 'fallbackReason': fallbackReason,
    'validationWarnings': validationWarnings,
  };

  factory LayoutDiagnostics.fromJson(Map<String, dynamic> j) =>
      LayoutDiagnostics(
        engineVersion: j['engineVersion'] as String? ?? 'generalized_v2',
        selectedHypothesis: j['selectedHypothesis'] as String? ?? 'unknown',
        totalSourceWords: (j['totalSourceWords'] as num?)?.toInt() ?? 0,
        assignedWords: (j['assignedWords'] as num?)?.toInt() ?? 0,
        missingWords: (j['missingWords'] as num?)?.toInt() ?? 0,
        duplicateWordAssignments:
            (j['duplicateWordAssignments'] as num?)?.toInt() ?? 0,
        brokenGraphCycles: (j['brokenGraphCycles'] as num?)?.toInt() ?? 0,
        estimatedSkewDegrees:
            (j['estimatedSkewDegrees'] as num?)?.toDouble() ?? 0.0,
        reconstructionMs: (j['reconstructionMs'] as num?)?.toDouble() ?? 0.0,
        fallbackUsed: j['fallbackUsed'] == true,
        fallbackReason: j['fallbackReason'] as String?,
        validationWarnings:
            (j['validationWarnings'] as List?)?.cast<String>() ?? const [],
      );
}

class LayoutDocument {
  static const int currentSchemaVersion = 2;

  final int schemaVersion;
  final int pageWidth;
  final int pageHeight;
  final String language;
  final List<LayoutWord> sourceWords;
  final List<LayoutLine> lines;
  final List<LayoutRegion> regions;
  final List<LayoutEdge> relationships;
  final List<String> readingOrder;
  final LayoutDiagnostics diagnostics;

  const LayoutDocument({
    this.schemaVersion = currentSchemaVersion,
    required this.pageWidth,
    required this.pageHeight,
    required this.language,
    required this.sourceWords,
    required this.lines,
    required this.regions,
    this.relationships = const [],
    required this.readingOrder,
    required this.diagnostics,
  });

  Map<String, dynamic> toJson() => {
    'schemaVersion': schemaVersion,
    'page': {'width': pageWidth, 'height': pageHeight},
    'language': language,
    'sourceWords': [for (final w in sourceWords) w.toJson()],
    'lines': [for (final l in lines) l.toJson()],
    'regions': [for (final r in regions) r.toJson()],
    'relationships': [for (final e in relationships) e.toJson()],
    'readingOrder': readingOrder,
    'diagnostics': diagnostics.toJson(),
  };

  factory LayoutDocument.fromJson(Map<String, dynamic> j) {
    final page = j['page'] as Map? ?? const {};
    return LayoutDocument(
      schemaVersion: (j['schemaVersion'] as num?)?.toInt() ?? 2,
      pageWidth: (page['width'] as num?)?.toInt() ?? 0,
      pageHeight: (page['height'] as num?)?.toInt() ?? 0,
      language: j['language'] as String? ?? 'en',
      sourceWords: (j['sourceWords'] as List? ?? const [])
          .map((w) => LayoutWord.fromJson(Map<String, dynamic>.from(w as Map)))
          .toList(),
      lines: (j['lines'] as List? ?? const [])
          .map((l) => LayoutLine.fromJson(Map<String, dynamic>.from(l as Map)))
          .toList(),
      regions: (j['regions'] as List? ?? const [])
          .map((r) => LayoutRegion.fromJson(Map<String, dynamic>.from(r as Map)))
          .toList(),
      relationships: (j['relationships'] as List? ?? const [])
          .map((e) => LayoutEdge.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList(),
      readingOrder: (j['readingOrder'] as List? ?? const []).cast<String>(),
      diagnostics: LayoutDiagnostics.fromJson(
        Map<String, dynamic>.from(j['diagnostics'] as Map? ?? const {}),
      ),
    );
  }
}

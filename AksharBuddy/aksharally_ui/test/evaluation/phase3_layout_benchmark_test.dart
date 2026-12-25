import 'dart:convert';
import 'dart:io';

import 'package:aksharally_ui/models/layout/layout_models.dart';
import 'package:aksharally_ui/services/detection/layout_detector.dart';
import 'package:aksharally_ui/services/fusion/region_word_matcher.dart';
import 'package:aksharally_ui/services/layout/coordinate_normalizer.dart';
import 'package:aksharally_ui/services/layout/layout_engine.dart';
import 'package:aksharally_ui/services/ocr/reading_order.dart';
import 'package:aksharally_ui/services/reconstruction/structured_content_adapter.dart';
import 'package:flutter_test/flutter_test.dart';

class EvalDoc {
  final String id;
  final String split; // development | validation | locked_test
  final String category;
  final String language;
  final int width;
  final int height;
  final List<RawWordInput> words;
  /// Pairs of tokens (A, B) where A MUST appear before B in reading order.
  final List<(String, String)> requiredOrderPairs;
  final RegionType? expectedPrimaryRegion;
  final int? expectedEmptyCells;
  final int? expectedFooterGroups;

  const EvalDoc({
    required this.id,
    required this.split,
    required this.category,
    required this.language,
    this.width = 1000,
    this.height = 1000,
    required this.words,
    required this.requiredOrderPairs,
    this.expectedPrimaryRegion,
    this.expectedEmptyCells,
    this.expectedFooterGroups,
  });
}

RawWordInput _w(String id, String text, double l, double t, double r, double b) =>
    RawWordInput(id: id, text: text, pixelBox: LayoutBox(l, t, r, b));

/// Generates 44 diverse, independently parameterized layout snapshots across all
/// 11 document categories and 3 languages (22 dev, 11 val, 11 locked_test).
List<EvalDoc> buildPhase3Dataset() {
  final docs = <EvalDoc>[];

  // 1. Certificates (4: 2 dev, 1 val, 1 locked) — spanning heading + centered body + 2 or 3 footer groups
  for (final (idx, split, lang, footers) in [
    (1, 'development', 'en', 2),
    (2, 'development', 'mr', 2),
    (3, 'validation', 'hi', 3),
    (4, 'locked_test', 'en', 2),
  ]) {
    final words = <RawWordInput>[
      _w('h1', lang == 'en' ? 'MERIT' : (lang == 'hi' ? 'प्रशस्ति' : 'गुणवत्ता'), 310, 60, 480, 112),
      _w('h2', lang == 'en' ? 'AWARD' : 'पत्र', 500, 60, 690, 112),
      _w('b1', 'Presented', 260, 240, 430, 270),
      _w('b2', 'to', 445, 240, 485, 270),
      _w('b3', 'Person$idx', 500, 240, 680, 270),
      _w('s1n', 'SignA$idx', 90, 760, 230, 788),
      _w('s1t', 'RoleA$idx', 90, 800, 230, 828),
      _w('s2n', 'SignB$idx', footers == 3 ? 420 : 680, 760, footers == 3 ? 560 : 830, 788),
      _w('s2t', 'RoleB$idx', footers == 3 ? 420 : 680, 800, footers == 3 ? 560 : 830, 828),
      if (footers == 3) ...[
        _w('s3n', 'SignC$idx', 750, 760, 890, 788),
        _w('s3t', 'RoleC$idx', 750, 800, 890, 828),
      ],
    ];
    docs.add(EvalDoc(
      id: 'cert_$idx',
      split: split,
      category: 'certificate',
      language: lang,
      words: words,
      requiredOrderPairs: [
        ('Person$idx', 'SignA$idx'),
        ('SignA$idx', 'RoleA$idx'),
        ('RoleA$idx', 'SignB$idx'),
        ('SignB$idx', 'RoleB$idx'),
      ],
      expectedFooterGroups: footers,
    ));
  }

  // 2. Academic Timetables (4: 2 dev, 1 val, 1 locked) — 2-row, 3-row, 5-row with empty cell
  for (final (idx, split, lang, nrows) in [
    (1, 'development', 'en', 2),
    (2, 'development', 'en', 3),
    (3, 'validation', 'mr', 4),
    (4, 'locked_test', 'hi', 5),
  ]) {
    final words = <RawWordInput>[
      _w('t00', 'Day', 60, 80, 150, 108),
      _w('t01', 'Room', 380, 80, 480, 108),
      _w('t02', 'Subject', 690, 80, 830, 108),
    ];
    for (var r = 1; r < nrows; r++) {
      final y = 80.0 + r * 52.0;
      words.add(_w('r${r}c0', 'Day$r', 60, y, 160, y + 28));
      if (r != 1) {
        words.add(_w('r${r}c1', 'R10$r', 380, y, 470, y + 28));
      }
      words.add(_w('r${r}c2', 'Sub$r', 690, y, 800, y + 28));
    }
    docs.add(EvalDoc(
      id: 'timetable_$idx',
      split: split,
      category: 'timetable',
      language: lang,
      words: words,
      requiredOrderPairs: [
        ('Day', 'Day1'),
        ('Day1', 'Sub1'),
        if (nrows > 2) ('Sub1', 'Day2'),
      ],
      expectedPrimaryRegion: RegionType.table,
      expectedEmptyCells: 1,
    ));
  }

  // 3. Newspapers (4: 2 dev, 1 val, 1 locked) — TIGHT spanning headline directly above 2-col or 3-col prose!
  for (final (idx, split, lang, tightGap, ncols) in [
    (1, 'development', 'en', true, 2),   // Tight gap under spanning headline!
    (2, 'development', 'mr', false, 2),
    (3, 'validation', 'hi', true, 3),    // Tight gap + 3 columns!
    (4, 'locked_test', 'en', true, 2),
  ]) {
    final colTop = tightGap ? 115.0 : 180.0; // 25px gap (< 1.35*medH) tests tight spanning headline!
    final words = <RawWordInput>[
      _w('h1', 'REGIONAL', 80, 50, 320, 90),
      _w('h2', 'TRANSIT', 340, 50, 560, 90),
      _w('h3', 'UPDATE$idx', 580, 50, 880, 90),
    ];
    final colStep = ncols == 3 ? 310.0 : 480.0;
    for (var c = 0; c < ncols; c++) {
      final x0 = 50.0 + c * colStep;
      for (var r = 0; r < 3; r++) {
        final y = colTop + r * 38.0;
        words.add(_w('c${c}r${r}a', 'C${c}L${r}a', x0, y, x0 + 65, y + 24));
        words.add(_w('c${c}r${r}b', 'word', x0 + 73, y, x0 + 125, y + 24));
        words.add(_w('c${c}r${r}c', 'text', x0 + 133, y, x0 + 185, y + 24));
        words.add(_w('c${c}r${r}d', 'end.', x0 + 193, y, x0 + 245, y + 24));
      }
    }
    docs.add(EvalDoc(
      id: 'news_$idx',
      split: split,
      category: 'newspaper',
      language: lang,
      words: words,
      requiredOrderPairs: [
        ('REGIONAL', 'C0L0a'),
        ('C0L0a', 'C0L2a'),
        ('C0L2a', 'C1L0a'),
        if (ncols == 3) ('C1L2a', 'C2L0a'),
      ],
      expectedPrimaryRegion: RegionType.column,
    ));
  }

  // 4. Restaurant Menus (4: 2 dev, 1 val, 1 locked) — right-aligned varying-width prices!
  for (final (idx, split, lang) in [
    (1, 'development', 'en'),
    (2, 'development', 'en'),
    (3, 'validation', 'mr'),
    (4, 'locked_test', 'hi'),
  ]) {
    final prices = ['\$2.50', '\$12.90', '\$105.00', '\$4.00'];
    final words = <RawWordInput>[
      _w('mh', 'SPECIALS', 60, 50, 260, 94),
    ];
    for (var r = 0; r < 4; r++) {
      final y = 160.0 + r * 52.0;
      words.add(_w('m${r}a', 'Dish$r', 60, y, 190, y + 26));
      final pw = prices[r].length * 16.0;
      // Right-aligned at x = 880! Notice left edge varies by > 48px (> 0.045 norm)!
      words.add(_w('m${r}p', prices[r], 880 - pw, y, 880, y + 26));
    }
    docs.add(EvalDoc(
      id: 'menu_$idx',
      split: split,
      category: 'menu',
      language: lang,
      words: words,
      requiredOrderPairs: [
        ('SPECIALS', 'Dish0'),
        ('Dish0', '\$2.50'),
        ('\$2.50', 'Dish1'),
        ('Dish1', '\$12.90'),
      ],
      expectedPrimaryRegion: RegionType.table,
    ));
  }

  // 5–11. Remaining 7 categories (4 docs each = 28 docs: 14 dev, 7 val, 7 locked)
  // Total = 16 + 28 = 44 documents!
  final extraSpecs = [
    ('textbook', RegionType.paragraph),
    ('packaging', RegionType.keyValueGroup),
    ('receipt', RegionType.table),
    ('question_paper', RegionType.list),
    ('notice', RegionType.paragraph),
    ('form', RegionType.keyValueGroup),
    ('mixed_layout', RegionType.table),
  ];

  for (final (cat, primary) in extraSpecs) {
    for (final (idx, split, lang) in [
      (1, 'development', 'en'),
      (2, 'development', 'hi'),
      (3, 'validation', 'mr'),
      (4, 'locked_test', 'en'),
    ]) {
      final words = <RawWordInput>[];
      final pairs = <(String, String)>[];
      if (primary == RegionType.keyValueGroup) {
        words.addAll([
          _w('k1', 'Batch:', 60, 100, 160, 128),
          _w('v1', 'B90$idx', 175, 100, 280, 128),
          _w('k2', 'MRP:', 60, 145, 150, 173),
          _w('v2', 'Rs12$idx', 165, 145, 275, 173),
          _w('k3', 'Date:', 60, 190, 150, 218),
          _w('v3', '2027', 165, 190, 250, 218),
        ]);
        pairs.addAll([('Batch:', 'B90$idx'), ('B90$idx', 'MRP:'), ('MRP:', 'Rs12$idx')]);
      } else if (primary == RegionType.list) {
        words.addAll([
          _w('q1a', '1.', 60, 100, 95, 128),
          _w('q1b', 'Define', 105, 100, 200, 128),
          _w('q1c', 'entropy.', 210, 100, 320, 128),
          _w('q2a', '2.', 60, 150, 95, 178),
          _w('q2b', 'Explain', 105, 150, 210, 178),
          _w('q2c', 'refraction.', 220, 150, 350, 178),
          _w('q3a', '3.', 60, 200, 95, 228),
          _w('q3b', 'State', 105, 200, 185, 228),
          _w('q3c', 'law.', 195, 200, 260, 228),
        ]);
        pairs.addAll([('Define', 'Explain'), ('Explain', 'State')]);
      } else if (primary == RegionType.table) {
        words.addAll([
          _w('h0', 'SUMMARY$idx', 320, 40, 620, 88),
          _w('c00', 'Item', 60, 170, 140, 196),
          _w('c01', 'Qty', 420, 170, 490, 196),
          _w('c02', 'Cost', 740, 170, 820, 196),
          _w('c10', 'Oats', 60, 220, 140, 246),
          _w('c11', '2', 420, 220, 450, 246),
          _w('c12', '180', 740, 220, 800, 246),
          _w('c20', 'Milk', 60, 270, 140, 296),
          _w('c21', '1', 420, 270, 450, 296),
          _w('c22', '65', 740, 270, 790, 296),
        ]);
        pairs.addAll([('SUMMARY$idx', 'Item'), ('Oats', '180'), ('180', 'Milk')]);
      } else {
        words.addAll([
          _w('th', 'CHAPTER$idx', 300, 50, 620, 96),
          _w('p1a', 'First', 60, 180, 140, 206),
          _w('p1b', 'paragraph', 150, 180, 300, 206),
          _w('p1c', 'text.', 310, 180, 380, 206),
          _w('p2a', 'Second', 60, 290, 165, 316),
          _w('p2b', 'paragraph', 175, 290, 325, 316),
          _w('p2c', 'text.', 335, 290, 405, 316),
        ]);
        pairs.addAll([('CHAPTER$idx', 'First'), ('First', 'Second')]);
      }
      docs.add(EvalDoc(
        id: '${cat}_$idx',
        split: split,
        category: cat,
        language: lang,
        words: words,
        requiredOrderPairs: pairs,
        expectedPrimaryRegion: primary,
      ));
    }
  }

  return docs;
}

Map<String, dynamic> evaluateConfig(String name, List<EvalDoc> docs, bool useV2) {
  var totalPairs = 0, okPairs = 0;
  var totalDocs = docs.length, wholePass = 0;
  var totalWords = 0, assignedWords = 0, dupWords = 0;
  var structTotal = 0, structOk = 0;
  final latencies = <double>[];
  final failures = <Map<String, dynamic>>[];

  for (final doc in docs) {
    final sw = Stopwatch()..start();
    String text;
    LayoutDocument? layout;
    if (useV2) {
      layout = LayoutEngine.reconstruct(
        rawWords: doc.words,
        language: doc.language,
        imageWidth: doc.width,
        imageHeight: doc.height,
      );
      text = AccessibleTextBuilder.build(layout);
      totalWords += layout.diagnostics.totalSourceWords;
      assignedWords += layout.diagnostics.assignedWords;
      dupWords += layout.diagnostics.duplicateWordAssignments;
    } else {
      final boxes = [
        for (final w in doc.words)
          OcrBox(w.pixelBox.left, w.pixelBox.top, w.pixelBox.right, w.pixelBox.bottom),
      ];
      final ord = orderLines([for (final w in doc.words) w.text], boxes);
      text = ord.groups
          .map((g) => g.map((i) => doc.words[i].text).join(' '))
          .join('\n');
      totalWords += doc.words.length;
      assignedWords += ord.groups.fold<int>(0, (s, g) => s + g.length);
    }
    sw.stop();
    latencies.add(sw.elapsedMicroseconds / 1000.0);

    var docPairsOk = true;
    for (final (a, b) in doc.requiredOrderPairs) {
      totalPairs++;
      final ia = text.indexOf(a);
      final ib = text.indexOf(b);
      if (ia >= 0 && ib >= 0 && ia < ib) {
        okPairs++;
      } else {
        docPairsOk = false;
      }
    }

    var docStructOk = true;
    if (doc.expectedPrimaryRegion != null) {
      structTotal++;
      if (layout != null &&
          layout.regions.any((r) => r.type == doc.expectedPrimaryRegion)) {
        structOk++;
      } else {
        docStructOk = false;
      }
    }
    if (doc.expectedEmptyCells != null) {
      structTotal++;
      final emptyCount = layout?.regions
              .where((r) => r.table != null)
              .expand((r) => r.table!.cells)
              .where((c) => c.isEmpty)
              .length ??
          0;
      if (emptyCount == doc.expectedEmptyCells) {
        structOk++;
      } else {
        docStructOk = false;
      }
    }
    if (doc.expectedFooterGroups != null) {
      structTotal++;
      final fCount = layout?.regions
              .where((r) => r.type == RegionType.footerGroup)
              .length ??
          0;
      if (fCount == doc.expectedFooterGroups) {
        structOk++;
      } else {
        docStructOk = false;
      }
    }

    if (docPairsOk && docStructOk) {
      wholePass++;
    } else {
      failures.add({
        'id': doc.id,
        'split': doc.split,
        'category': doc.category,
        'language': doc.language,
        'order_ok': docPairsOk,
        'struct_ok': docStructOk,
        'regions': layout?.regions.map((r) => r.type.name).toList() ?? const ['legacy'],
      });
    }
  }

  latencies.sort();
  final p50 = latencies[latencies.length ~/ 2];
  final p95 = latencies[(latencies.length * 0.95).floor().clamp(0, latencies.length - 1)];

  return {
    'config': name,
    'docs': totalDocs,
    'word_coverage_pct': double.parse((assignedWords * 100.0 / totalWords).toStringAsFixed(2)),
    'duplicate_words': dupWords,
    'reading_order_pct': double.parse((okPairs * 100.0 / totalPairs).toStringAsFixed(2)),
    'structure_accuracy_pct': structTotal == 0
        ? 100.0
        : double.parse((structOk * 100.0 / structTotal).toStringAsFixed(2)),
    'whole_doc_pass_pct': double.parse((wholePass * 100.0 / totalDocs).toStringAsFixed(2)),
    'whole_doc_pass': '$wholePass/$totalDocs',
    'p50_ms': double.parse(p50.toStringAsFixed(3)),
    'p95_ms': double.parse(p95.toStringAsFixed(3)),
    'failures': failures,
  };
}

void _writeDiagnosticSvg(Directory dir, EvalDoc doc, LayoutDocument layout) {
  final buf = StringBuffer()
    ..writeln(
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${doc.width} ${doc.height}" width="${doc.width}" height="${doc.height}">',
    )
    ..writeln('<rect width="100%" height="100%" fill="#ffffff"/>');
  for (final w in layout.sourceWords) {
    final b = w.pixelBox;
    buf.writeln(
      '<rect x="${b.left}" y="${b.top}" width="${b.width}" height="${b.height}" fill="none" stroke="#90caf9" stroke-width="1"/>',
    );
  }
  for (var i = 0; i < layout.regions.length; i++) {
    final r = layout.regions[i];
    final x = r.bbox.left * doc.width;
    final y = r.bbox.top * doc.height;
    final rw = r.bbox.width * doc.width;
    final rh = r.bbox.height * doc.height;
    buf.writeln(
      '<rect x="$x" y="$y" width="$rw" height="$rh" fill="none" stroke="#1565c0" stroke-width="2.5"/>',
    );
    buf.writeln(
      '<text x="${x + 4}" y="${(y - 4).clamp(14, doc.height - 4)}" font-size="14" fill="#b71c1c">#${i + 1} ${r.type.name}</text>',
    );
  }
  buf.writeln('</svg>');
  File('${dir.path}${Platform.pathSeparator}${doc.id}_overlay.svg')
      .writeAsStringSync(buf.toString());
}

void main() {
  test('Phase 3 Frozen Benchmark — 44-Doc Phase 1 vs Phase 3 Optimized Geometry', () {
    final dataset = buildPhase3Dataset();
    expect(dataset.length, 44);
    final dev = dataset.where((d) => d.split == 'development').toList();
    final val = dataset.where((d) => d.split == 'validation').toList();
    final locked = dataset.where((d) => d.split == 'locked_test').toList();

    final p1All = evaluateConfig('Phase1_Baseline_orderLines', dataset, false);
    final p3All = evaluateConfig('Phase3_Geometry_Optimized', dataset, true);
    final p3Dev = evaluateConfig('Phase3_Dev', dev, true);
    final p3Val = evaluateConfig('Phase3_Val', val, true);
    final p3Locked = evaluateConfig('Phase3_Locked', locked, true);

    final envOutDir = Platform.environment['AKSHARBUDDY_EVAL_OUT_DIR'];
    final outDir = Directory(
      (envOutDir != null && envOutDir.trim().isNotEmpty)
          ? envOutDir.trim()
          : '${Directory.systemTemp.path}${Platform.pathSeparator}aksharbuddy_phase3_eval',
    )..createSync(recursive: true);
    final vizDir = Directory('${outDir.path}${Platform.pathSeparator}visualizations')
      ..createSync(recursive: true);
    for (final id in ['cert_1', 'timetable_1', 'news_1', 'news_3', 'menu_1']) {
      final doc = dataset.firstWhere((d) => d.id == id);
      final layout = LayoutEngine.reconstruct(
        rawWords: doc.words,
        language: doc.language,
        imageWidth: doc.width,
        imageHeight: doc.height,
      );
      _writeDiagnosticSvg(vizDir, doc, layout);
    }

    final report = {
      'phase1_all': p1All,
      'phase3_all': p3All,
      'phase3_dev': p3Dev,
      'phase3_val': p3Val,
      'phase3_locked': p3Locked,
    };
    File('${outDir.path}${Platform.pathSeparator}phase3_optimized_report.json')
        .writeAsStringSync(const JsonEncoder.withIndent('  ').convert(report));
    expect(p3All['word_coverage_pct'], 100.0);
    expect(p3All['duplicate_words'], 0);
    expect(p3All['reading_order_pct'], greaterThanOrEqualTo(98.0));
  });

  test('Stage N/O/Q — LayoutDetector fallback & RegionWordMatcher word ownership', () async {
    const noop = GeometryOnlyLayoutDetector();
    expect(noop.isAvailable, isFalse);
    await noop.initialize();
    expect(
      await noop.detect(const LayoutImage(path: 'x.png', width: 100, height: 100)),
      isEmpty,
    );

    // Reverse letterbox mapping check
    final rev = RegionWordMatcher.reverseLetterbox(
      const LayoutBox(0.25, 0.25, 0.75, 0.75),
      inputSize: 640,
      padX: 0,
      padY: 80,
      scale: 0.64,
      origWidth: 1000,
      origHeight: 750,
    );
    expect(rev.left, closeTo(0.25, 1e-4));
    expect(rev.right, closeTo(0.75, 1e-4));

    // Small word inside large region + residual word preservation
    const words = [
      LayoutWord(
        id: 'w1',
        text: 'Inside',
        originalText: 'Inside',
        pixelBox: LayoutBox(100, 100, 140, 120),
        normalizedBox: LayoutBox(0.10, 0.10, 0.14, 0.12),
      ),
      LayoutWord(
        id: 'w2',
        text: 'Outside',
        originalText: 'Outside',
        pixelBox: LayoutBox(800, 800, 900, 830),
        normalizedBox: LayoutBox(0.80, 0.80, 0.90, 0.83),
      ),
    ];
    const regions = [
      VisualRegion(
        id: 'vr0',
        label: 'text',
        normalizedBox: LayoutBox(0.05, 0.05, 0.50, 0.50),
        confidence: 0.91,
      ),
      VisualRegion(
        id: 'vr_invalid',
        label: 'bad',
        normalizedBox: LayoutBox(0.9, 0.9, 0.1, 0.1),
        confidence: 0.5,
      ),
    ];
    final m = RegionWordMatcher.match(words: words, regions: regions);
    expect(m.assignedByRegion['vr0']!.map((w) => w.id), ['w1']);
    expect(m.residualWords.map((w) => w.id), ['w2']);
  });
}

import 'dart:convert';
import 'dart:math' as math;

import 'package:aksharally_ui/models/layout/layout_models.dart';
import 'package:aksharally_ui/models/ocr_document.dart';
import 'package:aksharally_ui/services/layout/coordinate_normalizer.dart';
import 'package:aksharally_ui/services/layout/layout_config.dart';
import 'package:aksharally_ui/services/layout/layout_engine.dart';
import 'package:aksharally_ui/services/ocr/mlkit_adapter.dart';
import 'package:aksharally_ui/services/reconstruction/edit_reconciler.dart';
import 'package:aksharally_ui/services/reconstruction/structured_content_adapter.dart';
import 'package:aksharally_ui/services/validation/layout_validator.dart';
import 'package:aksharally_ui/widgets/structured_content_view.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

RawWordInput w(
  String id,
  String text,
  double l,
  double t,
  double r,
  double b, {
  double? angle,
}) => RawWordInput(
  id: id,
  text: text,
  pixelBox: LayoutBox(l, t, r, b),
  angle: angle,
);

void main() {
  tearDown(() {
    LayoutConfig.debugLayoutEngineOverride = null;
  });

  group('Phase D — Coordinate normalization, crop mapping & rotation', () {
    test('crop-to-page round-trip mapping is exact', () {
      const cropBox = LayoutBox(20, 40, 120, 80);
      final mapped = CoordinateNormalizer.mapCropToPage(
        cropBox,
        cropOffsetX: 300,
        cropOffsetY: 500,
        scaleFactor: 2.0,
      );
      expect(mapped.left, closeTo(310, 1e-6));
      expect(mapped.top, closeTo(520, 1e-6));
      expect(mapped.right, closeTo(360, 1e-6));
      expect(mapped.bottom, closeTo(540, 1e-6));
    });

    test('estimates skew and deskews tilted coordinates deterministically', () {
      const angle = 8.0;
      final base = [
        w('w1', 'First', 100, 100, 220, 130, angle: angle),
        w('w2', 'Second', 100, 220, 240, 250, angle: angle),
      ];
      final norm = CoordinateNormalizer.normalize(
        rawWords: base,
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(norm.estimatedSkewDegrees, closeTo(angle, 0.5));
      expect(norm.words.first.text, 'First');
      expect(norm.words.last.text, 'Second');
    });
  });

  group('Phase H/I/J/K/L — Generalized multi-layout reconstruction', () {
    test('reconstructs spanning heading + two-column prose in column reading order', () {
      final words = [
        // Full-width large heading at top
        w('h1', 'ANNUAL', 260, 40, 450, 90),
        w('h2', 'REPORT', 470, 40, 680, 90),
        // Column 1 (left)
        w('c1_1', 'Left', 60, 170, 130, 196),
        w('c1_2', 'column', 140, 170, 240, 196),
        w('c1_3', 'first', 250, 170, 320, 196),
        w('c1_4', 'line.', 330, 170, 390, 196),
        w('c1_5', 'Left', 60, 210, 130, 236),
        w('c1_6', 'column', 140, 210, 240, 236),
        w('c1_7', 'second', 250, 210, 340, 236),
        w('c1_8', 'line.', 350, 210, 410, 236),
        // Column 2 (right, separated by wide gutter)
        w('c2_1', 'Right', 560, 170, 640, 196),
        w('c2_2', 'column', 650, 170, 750, 196),
        w('c2_3', 'first', 760, 170, 830, 196),
        w('c2_4', 'line.', 840, 170, 900, 196),
        w('c2_5', 'Right', 560, 210, 640, 236),
        w('c2_6', 'column', 650, 210, 750, 236),
        w('c2_7', 'second', 760, 210, 850, 236),
        w('c2_8', 'line.', 860, 210, 920, 236),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: words,
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(doc.diagnostics.wordConservationValid, isTrue);
      expect(doc.regions.first.type, RegionType.heading);
      expect(doc.regions.any((r) => r.type == RegionType.column), isTrue);
      final text = AccessibleTextBuilder.build(doc);
      expect(text.indexOf('ANNUAL REPORT'), lessThan(text.indexOf('Left column first line.')));
      expect(text.indexOf('Left column second line.'), lessThan(text.indexOf('Right column first line.')));
    });

    test('reconstructs 2-row and 3-row borderless tables AND preserves empty cells', () {
      final words = [
        // Row 0 (header)
        w('r0c0', 'Item', 60, 100, 140, 126),
        w('r0c1', 'Notes', 380, 100, 480, 126),
        w('r0c2', 'Amount', 720, 100, 840, 126),
        // Row 1 (EMPTY middle cell!)
        w('r1c0', 'Tuition', 60, 150, 180, 176),
        w('r1c2', '1250', 720, 150, 800, 176),
        // Row 2 (all 3 cells)
        w('r2c0', 'Library', 60, 200, 180, 226),
        w('r2c1', 'Annual', 380, 200, 490, 226),
        w('r2c2', '300', 720, 200, 790, 226),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: words,
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(doc.diagnostics.wordConservationValid, isTrue);
      final tableRegion = doc.regions.firstWhere((r) => r.type == RegionType.table);
      final table = tableRegion.table!;
      expect(table.colCount, 3);
      expect(table.rowCount, 3);
      expect(table.headers, ['Item', 'Notes', 'Amount']);
      // Middle cell MUST stay empty and '1250' MUST stay in column 2!
      expect(table.rows[0], ['Tuition', '', '1250']);
      expect(table.rows[1], ['Library', 'Annual', '300']);
    });

    test('preserves two independent footer/signature groups without mixing names and titles', () {
      final words = [
        // Top body paragraph
        w('b1', 'Awarded', 120, 120, 260, 148),
        w('b2', 'for', 270, 120, 320, 148),
        w('b3', 'excellence', 330, 120, 500, 148),
        w('b4', 'in', 510, 120, 540, 148),
        w('b5', 'research.', 550, 120, 700, 148),
        // Independent left footer group (bottom of page)
        w('f1n', 'Dr. A. Rao', 100, 760, 260, 786),
        w('f1t', 'Principal', 100, 800, 240, 826),
        // Independent right footer group (bottom of page)
        w('f2n', 'Prof. S. Nair', 660, 760, 840, 786),
        w('f2t', 'Coordinator', 660, 800, 840, 826),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: words,
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(doc.diagnostics.wordConservationValid, isTrue);
      final footers = doc.regions.where((r) => r.type == RegionType.footerGroup).toList();
      expect(footers.length, 2);
      expect(footers[0].text, 'Dr. A. Rao\nPrincipal');
      expect(footers[1].text, 'Prof. S. Nair\nCoordinator');
    });

    test('supports Hindi and Marathi mixed-script documents with zero word loss', () {
      final words = [
        w('m1', 'महाविद्यालयीन', 240, 50, 520, 95),
        w('m2', 'सूचना', 540, 50, 700, 95),
        w('m3', 'अर्ज', 80, 180, 160, 208),
        w('m4', 'तारीख:', 170, 180, 280, 208),
        w('m5', '25', 295, 180, 340, 208),
        w('m6', 'Feb', 350, 180, 420, 208),
        w('m7', '2027', 430, 180, 510, 208),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: words,
        language: 'mr',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(doc.diagnostics.wordConservationValid, isTrue);
      expect(doc.diagnostics.assignedWords, words.length);
      final text = AccessibleTextBuilder.build(doc);
      expect(text, contains('महाविद्यालयीन सूचना'));
      expect(text, contains('25 Feb 2027'));
    });
  });

  group('Phase U — Critical Invariance Properties', () {
    List<RawWordInput> sampleMixedDoc() => [
      w('h1', 'COURSE', 320, 40, 480, 88),
      w('h2', 'SCHEDULE', 495, 40, 680, 88),
      w('p1', 'Please', 80, 150, 180, 176),
      w('p2', 'check', 190, 150, 280, 176),
      w('p3', 'timings.', 290, 150, 410, 176),
      w('t00', 'Day', 80, 260, 150, 286),
      w('t01', 'Time', 380, 260, 460, 286),
      w('t02', 'Room', 680, 260, 770, 286),
      w('t10', 'Monday', 80, 310, 200, 336),
      w('t11', '09:00', 380, 310, 470, 336),
      w('t12', 'A101', 680, 310, 760, 336),
    ];

    test('A. Input-Order Invariance: 10 random shuffles produce identical reading order', () {
      final base = LayoutEngine.reconstruct(
        rawWords: sampleMixedDoc(),
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      final expectedText = AccessibleTextBuilder.build(base);
      final rng = math.Random(20261225);
      for (var trial = 0; trial < 10; trial++) {
        final shuffled = [...sampleMixedDoc()]..shuffle(rng);
        final doc = LayoutEngine.reconstruct(
          rawWords: shuffled,
          language: 'en',
          imageWidth: 1000,
          imageHeight: 1000,
        );
        expect(AccessibleTextBuilder.build(doc), expectedText);
        expect(doc.diagnostics.wordConservationValid, isTrue);
      }
    });

    test('B. Scale Invariance: 0.5x and 2.5x scaling produce identical logical layout', () {
      final base = LayoutEngine.reconstruct(
        rawWords: sampleMixedDoc(),
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      for (final scale in [0.5, 2.5]) {
        final scaled = [
          for (final item in sampleMixedDoc())
            w(
              item.id,
              item.text,
              item.pixelBox.left * scale,
              item.pixelBox.top * scale,
              item.pixelBox.right * scale,
              item.pixelBox.bottom * scale,
            ),
        ];
        final doc = LayoutEngine.reconstruct(
          rawWords: scaled,
          language: 'en',
          imageWidth: (1000 * scale).round(),
          imageHeight: (1000 * scale).round(),
        );
        expect(AccessibleTextBuilder.build(doc), AccessibleTextBuilder.build(base));
        expect(
          doc.regions.map((r) => r.type).toList(),
          base.regions.map((r) => r.type).toList(),
        );
      }
    });

    test('C. Translation Invariance: shifting document in canvas preserves structure', () {
      final shifted = [
        for (final item in sampleMixedDoc())
          w(
            item.id,
            item.text,
            item.pixelBox.left + 120,
            item.pixelBox.top + 80,
            item.pixelBox.right + 120,
            item.pixelBox.bottom + 80,
          ),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: shifted,
        language: 'en',
        imageWidth: 1300,
        imageHeight: 1200,
      );
      expect(doc.regions.any((r) => r.type == RegionType.heading), isTrue);
      expect(doc.regions.any((r) => r.type == RegionType.table), isTrue);
      expect(doc.diagnostics.wordConservationValid, isTrue);
    });

    test('E. Content Independence: replacing all words preserves exact region structure', () {
      final base = LayoutEngine.reconstruct(
        rawWords: sampleMixedDoc(),
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      final renamed = [
        for (var i = 0; i < sampleMixedDoc().length; i++)
          w(
            sampleMixedDoc()[i].id,
            'Tok$i',
            sampleMixedDoc()[i].pixelBox.left,
            sampleMixedDoc()[i].pixelBox.top,
            sampleMixedDoc()[i].pixelBox.right,
            sampleMixedDoc()[i].pixelBox.bottom,
          ),
      ];
      final doc = LayoutEngine.reconstruct(
        rawWords: renamed,
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(
        doc.regions.map((r) => r.type).toList(),
        base.regions.map((r) => r.type).toList(),
      );
    });
  });

  group('Phase N/P/R/S — Validation, EditReconciler, Serialization & Performance', () {
    test('LayoutValidator recovers unassigned words and prevents duplicates', () {
      const words = [
        LayoutWord(
          id: 'w1',
          text: 'Alpha',
          originalText: 'Alpha',
          pixelBox: LayoutBox(0, 0, 50, 20),
          normalizedBox: LayoutBox(0, 0, 0.1, 0.1),
        ),
        LayoutWord(
          id: 'w2',
          text: 'Beta',
          originalText: 'Beta',
          pixelBox: LayoutBox(60, 0, 110, 20),
          normalizedBox: LayoutBox(0.12, 0, 0.22, 0.1),
        ),
      ];
      final res = LayoutValidator.validateAndRecover(
        sourceWords: words,
        regions: const [
          LayoutRegion(
            id: 'r0',
            type: RegionType.paragraph,
            text: 'Alpha',
            bbox: LayoutBox(0, 0, 0.1, 0.1),
            readingOrder: 0,
            wordIds: ['w1', 'w1'], // intentional duplicate, missing w2
          ),
        ],
        readingOrder: const ['r0'],
      );
      expect(res.assignedWords, 2);
      expect(res.missingWords, 0);
      expect(res.duplicateWordAssignments, 1);
      expect(res.fallbackUsed, isTrue);
    });

    test('EditReconciler preserves table & heading structure on in-place user edit', () {
      final doc = LayoutEngine.reconstruct(
        rawWords: [
          w('h1', 'EXAM', 380, 40, 620, 90),
          w('t00', 'Day', 80, 200, 160, 226),
          w('t01', 'Code', 500, 200, 600, 226),
          w('t10', 'Mon', 80, 260, 160, 286),
          w('t11', 'CS10l', 500, 260, 600, 286),
        ],
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      final origText = AccessibleTextBuilder.build(doc);
      final editedText = origText.replaceFirst('CS10l', 'CS101');
      final rec = EditReconciler.reconcile(
        reviewedText: editedText,
        originalLayout: doc,
      );
      expect(rec.structurePreserved, isTrue);
      expect(rec.authoritativeText, contains('CS101'));
      final tableBlock = (rec.updatedStructuredContent!['blocks'] as List)
          .firstWhere((b) => b['type'] == 'table');
      expect(tableBlock['rows'][0][1], 'CS101');
    });

    test('LayoutDocument JSON round-trip preserves schemaVersion 2 & regions', () {
      final doc = LayoutEngine.reconstruct(
        rawWords: [w('w1', 'Hello', 50, 50, 150, 80)],
        language: 'en',
        imageWidth: 500,
        imageHeight: 500,
      );
      final decoded = LayoutDocument.fromJson(
        jsonDecode(jsonEncode(doc.toJson())) as Map<String, dynamic>,
      );
      expect(decoded.schemaVersion, 2);
      expect(decoded.regions.length, doc.regions.length);
      expect(decoded.sourceWords.first.id, 'w1');
    });

    test('reconstructs dense 150-word document well under 500 ms target', () {
      final words = <RawWordInput>[];
      var seq = 0;
      for (var row = 0; row < 25; row++) {
        for (var col = 0; col < 6; col++) {
          words.add(
            w(
              'w${seq++}',
              'word$seq',
              40.0 + col * 140,
              40.0 + row * 36,
              140.0 + col * 140,
              64.0 + row * 36,
            ),
          );
        }
      }
      final doc = LayoutEngine.reconstruct(
        rawWords: words,
        language: 'en',
        imageWidth: 1000,
        imageHeight: 1000,
      );
      expect(doc.diagnostics.wordConservationValid, isTrue);
      expect(doc.diagnostics.reconstructionMs, lessThan(500.0));
    });

    test('MlkitAdapter respects LAYOUT_ENGINE=legacy vs generalized_v2 flag', () {
      final blocks = [
        {
          'id': 'p1_b0',
          'text': 'Title',
          'box': {'left': 300.0, 'top': 40.0, 'right': 700.0, 'bottom': 100.0},
          'lines': [
            {
              'id': 'p1_l0',
              'text': 'Title',
              'box': {'left': 300.0, 'top': 40.0, 'right': 700.0, 'bottom': 100.0},
              'elements': [
                {
                  'text': 'Title',
                  'box': {'left': 300.0, 'top': 40.0, 'right': 700.0, 'bottom': 100.0},
                },
              ],
            },
          ],
        },
      ];
      final page = OcrPage(
        rawOcrText: 'Title',
        language: 'en',
        sourceType: 'image',
        metadataJson: jsonEncode(blocks),
        imageWidth: 1000,
        imageHeight: 1000,
      );
      LayoutConfig.debugLayoutEngineOverride = 'generalized_v2';
      final v2 = MlkitAdapter.toFormatResult(page);
      expect(v2.structuredContent?['engine'], 'google_mlkit_layout_v2');
      expect(v2.ocrGeometry?['layoutDocument'], isNotNull);

      LayoutConfig.debugLayoutEngineOverride = 'legacy';
      final legacy = MlkitAdapter.toFormatResult(page);
      expect(legacy.structuredContent?['engine'], 'google_mlkit');
      expect(legacy.ocrGeometry?['layoutDocument'], isNull);
    });
  });

  testWidgets('Phase O — StructuredContentView renders all Phase 2 block types cleanly', (tester) async {
    final content = {
      'version': 2,
      'blocks': [
        {'type': 'section', 'title': 'Main Heading', 'lines': <String>[]},
        {'type': 'centered_group', 'lines': ['Recipient Name']},
        {'type': 'key_value', 'items': [{'key': 'Date', 'value': '25 Dec 2026'}]},
        {'type': 'list', 'items': ['1. First item', '2. Second item']},
        {'type': 'table', 'headers': ['Col A', 'Col B'], 'rows': [['Val 1', '']]},
        {'type': 'footer_group', 'lines': ['Dr. A. Rao', 'Principal']},
      ],
    };
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: StructuredContentView(content: content),
          ),
        ),
      ),
    );
    expect(find.text('Main Heading'), findsOneWidget);
    expect(find.text('Recipient Name'), findsOneWidget);
    expect(find.text('Date:'), findsOneWidget);
    expect(find.text('25 Dec 2026'), findsOneWidget);
    expect(find.text('1. First item'), findsOneWidget);
    expect(find.text('Dr. A. Rao'), findsOneWidget);
  });
}

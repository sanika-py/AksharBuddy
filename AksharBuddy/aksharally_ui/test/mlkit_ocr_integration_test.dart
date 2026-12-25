import 'dart:convert';
import 'dart:io';

import 'package:aksharally_ui/models/ocr_document.dart';
import 'package:aksharally_ui/services/api_service.dart';
import 'package:aksharally_ui/services/formatting/local_formatter.dart';
import 'package:aksharally_ui/services/mlkit_ocr_service.dart';
import 'package:aksharally_ui/services/ocr/local_ocr_pipeline.dart';
import 'package:aksharally_ui/services/ocr/mlkit_adapter.dart';
import 'package:aksharally_ui/services/ocr/ocr_router.dart';
import 'package:aksharally_ui/services/ocr/ocr_rules.dart';
import 'package:aksharally_ui/services/ocr/reading_order.dart';
import 'package:aksharally_ui/services/ocr/recognition_fusion.dart';
import 'package:aksharally_ui/theme/app_settings.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory tempDir;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    tempDir = await Directory.systemTemp.createTemp('aksharbuddy_mlkit_test_');
    OcrRouter.debugIsAndroidOverride = true;
    OcrRouter.debugEngineOverride = 'mlkit';
    LocalOcrPipeline.debugRecognizerOverride = null;
  });

  tearDown(() async {
    OcrRouter.debugIsAndroidOverride = null;
    OcrRouter.debugEngineOverride = null;
    LocalOcrPipeline.debugRecognizerOverride = null;
    if (await tempDir.exists()) {
      await tempDir.delete(recursive: true);
    }
  });

  File writeTempBytes(String name, List<int> bytes) {
    final f = File('${tempDir.path}${Platform.pathSeparator}$name');
    f.writeAsBytesSync(bytes);
    return f;
  }

  final pngHeader = <int>[0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 0];
  final jpgHeader = <int>[0xFF, 0xD8, 0xFF, 0xE0, 0, 0x10, 0x4A, 0x46];
  final pdfHeader = <int>[0x25, 0x50, 0x44, 0x46, 0x2D, 0x31, 0x2E, 0x37];
  final docxHeader = <int>[0x50, 0x4B, 0x03, 0x04, 0x14, 0x00, 0x06, 0x00];

  group('Phase E/F/L — OcrRouter', () {
    test('routes Android PNG and extensionless JPEG camera file to ML Kit', () async {
      final png = writeTempBytes('photo.png', pngHeader);
      final cameraTmp = writeTempBytes('camera_capture_no_ext', jpgHeader);
      expect(await OcrRouter.resolve(png), OcrRouteTarget.localMlkit);
      expect(await OcrRouter.resolve(cameraTmp), OcrRouteTarget.localMlkit);
    });

    test('routes PDF and DOCX to existing backend pipeline', () async {
      final pdf = writeTempBytes('doc.pdf', pdfHeader);
      final docx = writeTempBytes('doc.docx', docxHeader);
      expect(await OcrRouter.resolve(pdf), OcrRouteTarget.backendLegacy);
      expect(await OcrRouter.resolve(docx), OcrRouteTarget.backendLegacy);
    });

    test('respects OCR_ENGINE=legacy reversible fallback', () async {
      OcrRouter.debugEngineOverride = 'legacy';
      final png = writeTempBytes('photo.png', pngHeader);
      expect(await OcrRouter.resolve(png), OcrRouteTarget.backendLegacy);
    });

    test('routes non-Android platforms to backendLegacy', () async {
      OcrRouter.debugIsAndroidOverride = false;
      final png = writeTempBytes('photo.png', pngHeader);
      expect(await OcrRouter.resolve(png), OcrRouteTarget.backendLegacy);
    });
  });

  group('Phase G — Language configuration & spatial RecognitionFusion', () {
    test('maps en, hi, mr to correct ML Kit scripts and rejects invalid', () {
      expect(MlkitOcrService.scriptFor('en'), TextRecognitionScript.latin);
      expect(MlkitOcrService.scriptFor('hi'), TextRecognitionScript.devanagiri);
      expect(MlkitOcrService.scriptFor('mr'), TextRecognitionScript.devanagiri);
      expect(() => MlkitOcrService.scriptFor('fr'), throwsArgumentError);
    });

    test('never reuses one Latin detection across multiple Devanagari lines', () {
      final deva = [
        RecognizedLineCandidate(
          text: 'Line 1',
          mlkitText: 'Line 1',
          box: const OcrBox(10, 10, 200, 40),
          confidence: 0.70,
          angle: 0,
          corners: const [],
          engine: 'devanagari',
          elements: const [],
        ),
        RecognizedLineCandidate(
          text: 'Line 2',
          mlkitText: 'Line 2',
          box: const OcrBox(10, 35, 200, 65),
          confidence: 0.70,
          angle: 0,
          corners: const [],
          engine: 'devanagari',
          elements: const [],
        ),
      ];
      final latin = [
        RecognizedLineCandidate(
          text: 'Line 1',
          mlkitText: 'Line 1',
          box: const OcrBox(10, 12, 200, 58),
          confidence: 0.95,
          angle: 0,
          corners: const [],
          engine: 'latin',
          elements: const [],
        ),
      ];
      final fused = RecognitionFusion.fuse(deva: deva, latin: latin, language: 'en');
      expect(fused.length, 2);
      expect(fused.where((l) => l.engine == 'latin').length, 1);
    });

    test('preserves genuine repeated words and numbers at distinct coordinates', () {
      final deva = [
        RecognizedLineCandidate(
          text: 'Rs 150',
          mlkitText: 'Rs 150',
          box: const OcrBox(10, 10, 120, 40),
          confidence: 0.9,
          angle: 0,
          corners: const [],
          engine: 'devanagari',
          elements: const [],
        ),
        RecognizedLineCandidate(
          text: 'Rs 150',
          mlkitText: 'Rs 150',
          box: const OcrBox(10, 100, 120, 130),
          confidence: 0.9,
          angle: 0,
          corners: const [],
          engine: 'devanagari',
          elements: const [],
        ),
      ];
      final fused = RecognitionFusion.fuse(deva: deva, latin: const [], language: 'en');
      expect(fused.length, 2);
      expect(fused.map((l) => l.text).toList(), ['Rs 150', 'Rs 150']);
    });

    test('fuses mixed-script Marathi + English document cleanly', () {
      final deva = [
        RecognizedLineCandidate(
          text: 'विद्यार्थ्यांनी वेळेवर यावे.',
          mlkitText: 'विद्यार्थ्यांनी वेळेवर यावे.',
          box: const OcrBox(20, 20, 400, 55),
          confidence: 0.92,
          angle: 0,
          corners: const [],
          engine: 'devanagari',
          elements: const [],
        ),
      ];
      final latin = [
        RecognizedLineCandidate(
          text: 'Room 204',
          mlkitText: 'Room 204',
          box: const OcrBox(20, 90, 180, 120),
          confidence: 0.94,
          angle: 0,
          corners: const [],
          engine: 'latin',
          elements: const [],
        ),
      ];
      final fused = RecognitionFusion.fuse(deva: deva, latin: latin, language: 'mr');
      expect(fused.map((l) => l.text).toList(), [
        'विद्यार्थ्यांनी वेळेवर यावे.',
        'Room 204',
      ]);
    });
  });

  group('Phase H/I — Rules, numerical protection & orientation deskew', () {
    test('strictNumbers never silently rewrites an uncertain number', () {
      final res = decide('Total Rs 150', ['Total Rs 160', 'Total Rs 160'], strictNumbers: true);
      expect(res.status, LineStatus.needsCheck);
      expect(res.text, 'Total Rs 150');
      expect(res.suggestion, 'Total Rs 160');
    });

    test('deskewBoxes rotates tilted lines back into upright order', () {
      final boxes = [const OcrBox(10, 10, 100, 30), const OcrBox(10, 50, 100, 70)];
      final corners = [
        [[10, 10], [100, 25], [96, 45], [6, 30]],
        [[10, 50], [100, 65], [96, 85], [6, 70]],
      ];
      final deskewed = deskewBoxes(boxes, corners, angles: [9.0, 9.0]);
      expect(deskewed.length, 2);
      expect(deskewed[0].top < deskewed[1].top, isTrue);
    });
  });

  group('Phase I/J — MlkitAdapter & LocalFormatter', () {
    test('preserves metadata, stable IDs, rawBlocks, and normalized coordinates', () {
      final blocks = [
        {
          'id': 'p1_b0',
          'text': 'Hello 2026',
          'box': {'left': 100.0, 'top': 200.0, 'right': 500.0, 'bottom': 250.0},
          'corners': const [],
          'lines': [
            {
              'id': 'p1_l0',
              'text': 'Hello 2026',
              'mlkitText': 'Hello 2026',
              'engine': 'latin',
              'status': 'needs_check',
              'reasons': ['low_confidence'],
              'retried': true,
              'box': {'left': 100.0, 'top': 200.0, 'right': 500.0, 'bottom': 250.0},
              'confidence': 0.42,
              'angle': 0.0,
              'corners': const [],
              'elements': [
                {
                  'text': 'Hello',
                  'box': {'left': 100.0, 'top': 200.0, 'right': 280.0, 'bottom': 250.0},
                  'confidence': 0.42,
                  'suspect': true,
                },
                {
                  'text': '2026',
                  'box': {'left': 300.0, 'top': 200.0, 'right': 500.0, 'bottom': 250.0},
                  'confidence': 0.95,
                  'suspect': false,
                },
              ],
            },
          ],
        },
      ];
      final page = OcrPage(
        rawOcrText: 'Hello 2026',
        language: 'en',
        sourceType: 'image',
        originalPath: '/tmp/test.jpg',
        recognitionImagePath: '/tmp/test.jpg',
        metadataJson: jsonEncode(blocks),
        rawBlocksJson: jsonEncode([{'id': 'raw_b0', 'text': 'Hello 2026'}]),
        imageWidth: 1000,
        imageHeight: 1000,
      );

      final res = MlkitAdapter.toFormatResult(page, profile: 'severe');
      expect(res.originalText, 'Hello 2026');
      expect(res.profile, 'severe');
      expect(res.fontSize, 22.0);
      expect(res.recommendedFont, 'Lexend');
      expect(res.ocrMetadata?.provider, 'local');
      expect(res.ocrMetadata?.engine, 'google_mlkit');
      expect(res.ocrMetadata?.cloudPages, 0);
      expect(res.ocrMetadata?.localPages, 1);
      expect(res.ocrMetadata?.fallbackUsed, isFalse);
      expect(res.ocrMetadata?.warnings, isNotEmpty);
      expect(res.structuredContent?['blocks'], isA<List>());
      final geom = res.ocrGeometry!;
      expect(geom['rawBlocks'], hasLength(1));
      final normBox = (geom['blocks'] as List).first['normalizedBox'] as Map;
      expect(normBox['left'], closeTo(0.1, 1e-6));
      expect(normBox['top'], closeTo(0.2, 1e-6));
    });

    test('rejects empty and failed OCR pages instead of returning success', () {
      const emptyPage = OcrPage(rawOcrText: '   ', language: 'en', sourceType: 'image', status: 'empty');
      const failedPage = OcrPage(rawOcrText: '', language: 'en', sourceType: 'image', status: 'failed', error: 'decode error');
      expect(() => MlkitAdapter.toFormatResult(emptyPage), throwsException);
      expect(() => MlkitAdapter.toFormatResult(failedPage), throwsException);
    });

    test('LocalFormatter matches backend dyslexia profiles and preserves user edits', () {
      final mild = LocalFormatter.formatToResult(
        rawText: 'One. Two. Three. Four.',
        profile: 'mild',
      );
      expect(mild.fontSize, 18.0);
      expect(mild.lineHeight, 1.6);
      expect(mild.processedText, 'One.\nTwo.\nThree.\n\nFour.');

      const page = OcrPage(rawOcrText: 'Old OCR', language: 'en', sourceType: 'image');
      final edited = page.edited('Corrected user text');
      expect(edited.displayText, 'Corrected user text');
      expect(edited.rawOcrText, 'Old OCR');
    });
  });

  group('Phase E/K/L — LocalOcrPipeline offline & cancellation', () {
    test('processes image format-only with ZERO backend URL or HTTP calls', () async {
      await AppSettings.setBackendUrl(''); // backend completely unconfigured!
      final imgFile = writeTempBytes('offline.png', pngHeader);
      LocalOcrPipeline.debugRecognizerOverride = ({
        required String path,
        required String language,
        required String sourceType,
        required String originalPath,
        bool importantNumbers = true,
        bool Function()? isCancelled,
        void Function(String stage)? onProgress,
      }) async => OcrPage(
        rawOcrText: 'Offline test text.',
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
      );

      final result = await LocalOcrPipeline.process(
        file: imgFile,
        language: 'en',
        profile: 'moderate',
      );
      expect(result.rawText, 'Offline test text.');
      expect(result.ocrMetadata?.engine, 'google_mlkit');
      expect(result.ocrMetadata?.provider, 'local');
    });

    test('aborts cleanly when ApiCancellationToken is cancelled', () async {
      final imgFile = writeTempBytes('cancel.png', pngHeader);
      final token = ApiCancellationToken()..cancel();
      await expectLater(
        LocalOcrPipeline.process(
          file: imgFile,
          language: 'en',
          profile: 'moderate',
          cancelToken: token,
        ),
        throwsException,
      );
    });

    test('sanitizes raw PlatformException and Java stack traces from OCR errors', () async {
      final imgFile = writeTempBytes('err.png', pngHeader);
      LocalOcrPipeline.debugRecognizerOverride = ({
        required String path,
        required String language,
        required String sourceType,
        required String originalPath,
        bool importantNumbers = true,
        bool Function()? isCancelled,
        void Function(String stage)? onProgress,
      }) async => throw Exception(
        'PlatformException(InputImageConverterError, java.lang.NullPointerException: Attempt to invoke virtual method on null, null, null)',
      );

      Object? caught;
      try {
        await LocalOcrPipeline.process(
          file: imgFile,
          language: 'en',
          profile: 'moderate',
        );
      } catch (e) {
        caught = e;
      }
      expect(caught, isNotNull);
      final msg = caught.toString();
      expect(msg, isNot(contains('PlatformException')));
      expect(msg, isNot(contains('java.lang.')));
      expect(msg, isNot(contains('NullPointerException')));
      expect(msg, contains('clearer photo'));
    });

    test('rejects empty and missing image files with user-friendly messages', () async {
      final emptyFile = writeTempBytes('empty.png', const []);
      await expectLater(
        LocalOcrPipeline.process(
          file: emptyFile,
          language: 'en',
          profile: 'moderate',
        ),
        throwsA(predicate((e) => e.toString().contains('empty'))),
      );

      final missingFile = File('${tempDir.path}/does_not_exist.png');
      await expectLater(
        LocalOcrPipeline.process(
          file: missingFile,
          language: 'en',
          profile: 'moderate',
        ),
        throwsA(predicate((e) => e.toString().contains('no longer available'))),
      );
    });
  });
}

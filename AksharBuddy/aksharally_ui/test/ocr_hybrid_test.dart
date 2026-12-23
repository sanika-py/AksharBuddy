import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:aksharally_ui/models/format_result.dart';
import 'package:aksharally_ui/screens/ocr_review_screen.dart';
import 'package:aksharally_ui/screens/settings_screen.dart';
import 'package:aksharally_ui/services/api_service.dart';
import 'package:aksharally_ui/theme/app_settings.dart';
import 'package:aksharally_ui/theme/ui_accessibility.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await AppSettings.load();
    await UIAccessibility.load();
  });

  test('FormatResult decodes legacy responses and new optional ocrMetadata', () {
    final legacy = FormatResult.fromJson({
      'processedText': 'Legacy text',
      'profile': 'moderate',
      'fontSize': 20,
      'lineHeight': 1.8,
      'letterSpacing': 1,
      'wordSpacing': 4,
      'paragraphSpacing': 16,
      'recommendedFont': 'Lexend',
      'originalText': 'Legacy text',
      'sourceType': 'image',
    });
    expect(legacy.ocrMetadata, isNull);
    expect(legacy.rawText, 'Legacy text');

    final modern = FormatResult.fromJson({
      'processedText': 'Marathi text',
      'profile': 'moderate',
      'fontSize': 20,
      'lineHeight': 1.8,
      'letterSpacing': 1,
      'wordSpacing': 4,
      'paragraphSpacing': 16,
      'recommendedFont': 'Lexend',
      'originalText': 'Marathi text',
      'sourceType': 'pdf',
      'structuredContent': {
        'type': 'document',
        'blocks': [
          {'type': 'paragraph', 'text': 'Marathi text'},
        ],
      },
      'ocrMetadata': {
        'provider': 'local',
        'engine': 'tesseract',
        'fallbackUsed': true,
        'warnings': ['Cloud OCR was unavailable; used local offline OCR instead.'],
        'cloudPages': 0,
        'localPages': 1,
        'nativePages': 1,
        'blankPages': [3],
        'failedPageNumbers': [],
      },
    });
    expect(modern.ocrMetadata, isNotNull);
    expect(modern.ocrMetadata!.fallbackUsed, isTrue);
    expect(modern.ocrMetadata!.hasNotice, isTrue);
    expect(modern.ocrMetadata!.warnings.single, contains('local offline OCR'));
    expect(modern.ocrMetadata!.localPages, 1);
    expect(modern.ocrMetadata!.nativePages, 1);
    expect(modern.ocrMetadata!.blankPages, [3]);

    // Clearing stale structuredContent on review edit
    final edited = modern.copyWith(
      originalText: 'Corrected text',
      processedText: 'Corrected text',
      clearStructuredContent: true,
    );
    expect(edited.structuredContent, isNull);
    expect(edited.rawText, 'Corrected text');
  });

  test('AppSettings cloud OCR consent defaults false, persists, and revokes', () async {
    expect(AppSettings.cloudOcrConsent, isFalse);

    await AppSettings.setCloudOcrConsent(true);
    expect(AppSettings.cloudOcrConsent, isTrue);
    await AppSettings.load();
    expect(AppSettings.cloudOcrConsent, isTrue);

    await AppSettings.setCloudOcrConsent(false);
    expect(AppSettings.cloudOcrConsent, isFalse);
    await AppSettings.load();
    expect(AppSettings.cloudOcrConsent, isFalse);
  });

  test('ApiService sends cloudConsent only when explicitly approved and supports cancellation', () async {
    HttpOverrides.global = null;
    final uploadedBodies = <String>[];
    final deletedPaths = <String>[];
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    server.listen((request) async {
      final rawBody = await utf8.decoder.bind(request).join();
      if (request.method == 'POST' && request.uri.path == '/api/extraction-jobs') {
        uploadedBodies.add(rawBody);
        request.response.statusCode = 202;
        request.response.headers.contentType = ContentType.json;
        request.response.write(jsonEncode({'status': 'success', 'jobId': 'job-${uploadedBodies.length}'}));
      } else if (request.method == 'GET') {
        request.response.headers.contentType = ContentType.json;
        request.response.write(
          jsonEncode({
            'status': 'success',
            'state': 'complete',
            'stage': 'Ready to check',
            'result': {
              'profile': 'moderate',
              'fontSize': 20,
              'lineHeight': 1.8,
              'letterSpacing': 1,
              'wordSpacing': 4,
              'paragraphSpacing': 16,
              'recommendedFont': 'Lexend',
              'originalText': 'Nina has 12 books.',
              'processedText': 'Nina has 12 books.',
              'sourceType': 'image',
              'ocrMetadata': {
                'provider': 'local',
                'engine': 'tesseract',
                'fallbackUsed': false,
                'warnings': [],
              },
            },
          }),
        );
      } else if (request.method == 'DELETE') {
        deletedPaths.add(request.uri.path);
        request.response.headers.contentType = ContentType.json;
        request.response.write(jsonEncode({'status': 'success'}));
      }
      await request.response.close();
    });

    final dir = await Directory.systemTemp.createTemp('buddy-phase8-test');
    try {
      await AppSettings.setBackendUrl('http://127.0.0.1:${server.port}');
      final file = await File('${dir.path}/sample.png').writeAsBytes([1, 2, 3]);

      // 1) Local-only default: cloudConsent is NOT sent
      await AppSettings.setCloudOcrConsent(false);
      final localRes = await ApiService.processImage(file, language: 'mr');
      expect(localRes.rawText, 'Nina has 12 books.');
      expect(uploadedBodies.last, isNot(contains('cloudConsent')));

      // 2) Explicitly consented: cloudConsent=true IS sent
      await AppSettings.setCloudOcrConsent(true);
      await ApiService.processImage(file, language: 'mr');
      expect(uploadedBodies.last, contains('name="cloudConsent"'));
      expect(uploadedBodies.last, contains('true'));

      // 3) Pre-cancelled token throws immediately without posting
      final beforePosts = uploadedBodies.length;
      final token = ApiCancellationToken()..cancel();
      await expectLater(
        ApiService.processImage(file, cancelToken: token),
        throwsA(predicate((e) => e.toString().contains('Reading cancelled.'))),
      );
      expect(uploadedBodies.length, beforePosts);
      expect(deletedPaths, isNotEmpty);
    } finally {
      await server.close(force: true);
      await dir.delete(recursive: true);
    }
  });

  testWidgets('SettingsScreen cloud OCR switch defaults off and toggles consent', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: UIAccessibility.buildTheme(),
        home: const Scaffold(body: SafeArea(child: SettingsScreen())),
      ),
    );
    await tester.pumpAndSettle();

    final toggle = find.text('Allow cloud OCR (OCR.space)');
    expect(toggle, findsOneWidget);
    expect(AppSettings.cloudOcrConsent, isFalse);

    await tester.ensureVisible(toggle);
    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(AppSettings.cloudOcrConsent, isTrue);

    await tester.tap(toggle);
    await tester.pumpAndSettle();
    expect(AppSettings.cloudOcrConsent, isFalse);
  });

  testWidgets('OcrReviewScreen displays fallback warning and returns edited text', (tester) async {
    String? returned;
    await tester.pumpWidget(
      MaterialApp(
        theme: UIAccessibility.buildTheme(),
        home: Builder(
          builder: (context) => ElevatedButton(
            onPressed: () async {
              returned = await Navigator.push<String>(
                context,
                MaterialPageRoute(
                  builder: (_) => OcrReviewScreen(
                    text: 'Original OCR',
                    source: File('sample.pdf'),
                    ocrMetadata: const OcrMetadata(
                      provider: 'local',
                      fallbackUsed: true,
                      warnings: ['Cloud OCR was unavailable; used local offline OCR instead.'],
                    ),
                  ),
                ),
              );
            },
            child: const Text('Open review'),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Open review'));
    await tester.pumpAndSettle();

    expect(
      find.text('Cloud OCR was unavailable; used local offline OCR instead.'),
      findsOneWidget,
    );
    await tester.enterText(find.byType(TextField), 'Corrected Marathi text');
    await tester.tap(find.text('Continue with this text'));
    await tester.pumpAndSettle();
    expect(returned, 'Corrected Marathi text');
  });
}

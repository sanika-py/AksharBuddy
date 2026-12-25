// Adapted from HadeelB06/ML_KIT_AKSHARBUDDY (commit cc31524).
import 'dart:convert';
import 'dart:io';
import 'dart:math' show Point;
import 'package:flutter/material.dart';
import 'package:google_mlkit_text_recognition/google_mlkit_text_recognition.dart';
import '../models/ocr_document.dart';
import 'ocr/ocr_rules.dart';
import 'ocr/reading_order.dart';
import 'ocr/recognition_fusion.dart';
import 'ocr/region_retry.dart';

/// What the review UI should surface. Lines already verified or corrected are
/// not shown as doubtful even if ML Kit's raw score was low.
class OcrReviewPolicy {
  static const provisionalLowConfidence = 0.5;
  static const provisionalManyLowFraction = 0.35;

  static List<Map<String, dynamic>> doubtfulWords(OcrPage page) => [
    for (final b in page.blocks)
      for (final l in (b['lines'] as List? ?? const []))
        if (l['status'] != 'verified' && l['status'] != 'corrected')
          for (final e in (l['elements'] as List? ?? const []))
            if (e['suspect'] == true ||
                (l['status'] == null &&
                    e['confidence'] is num &&
                    e['confidence'] < provisionalLowConfidence))
              Map<String, dynamic>.from(e as Map),
  ];

  static bool difficult(OcrPage page) {
    final words = [
      for (final b in page.blocks)
        for (final l in (b['lines'] as List? ?? const []))
          ...(l['elements'] as List? ?? const []),
    ].length;
    return words > 0 &&
        doubtfulWords(page).length / words >= provisionalManyLowFraction;
  }

  static int linesToCheck(OcrPage page) => [
    for (final b in page.blocks)
      for (final l in (b['lines'] as List? ?? const []))
        if (l['status'] == 'needs_check') l,
  ].length;
}

/// Confidence-guided, fully on-device Android ML Kit OCR for English, Hindi,
/// Marathi, and mixed-script documents.
class MlkitOcrService {
  static TextRecognizer? _deva;
  static TextRecognizer? _latin;
  static TextRecognizer get _devaR =>
      _deva ??= TextRecognizer(script: TextRecognitionScript.devanagiri);
  static TextRecognizer get _latinR =>
      _latin ??= TextRecognizer(script: TextRecognitionScript.latin);

  static const maxRetryLines = 16;
  static const smallTextHeight = 20.0;
  static const maxImageDimension = 12000;
  static const maxImagePixels = 64000000;
  static const rules = OcrRuleConfig();
  static final _amPm = RegExp(r'^[ap]\.?m\.?$', caseSensitive: false);

  static TextRecognitionScript scriptFor(String language) => switch (language) {
    'en' => TextRecognitionScript.latin,
    'hi' || 'mr' => TextRecognitionScript.devanagiri,
    _ => throw ArgumentError('Choose English, Hindi or Marathi.'),
  };

  /// Releases native ML Kit recognizers safely.
  static Future<void> dispose() async {
    await _deva?.close();
    await _latin?.close();
    _deva = null;
    _latin = null;
  }

  Future<OcrPage> recognize({
    required String path,
    required String language,
    required String sourceType,
    required String originalPath,
    int pageNumber = 1,
    bool importantNumbers = true,
    bool Function()? isCancelled,
    void Function(String stage)? onProgress,
  }) async {
    String? upscaledPath;
    try {
      if (!Platform.isAndroid) {
        throw UnsupportedError('On-device ML Kit OCR requires Android.');
      }
      scriptFor(language); // validates language code
      if (isCancelled?.call() == true) {
        return _cancelledPage(language, sourceType, originalPath, path, pageNumber);
      }

      onProgress?.call('Reading text on device');
      final dims = await RegionRetry.readImageDimensions(path);
      if (dims != null &&
          (dims.$1 > maxImageDimension ||
              dims.$2 > maxImageDimension ||
              dims.$1 * dims.$2 > maxImagePixels)) {
        throw ArgumentError(
          'This image resolution is too large to process safely on device. Please crop or resize the photo.',
        );
      }
      final input = InputImage.fromFilePath(path);
      var devaRaw = await _devaR.processImage(input);
      if (isCancelled?.call() == true) {
        return _cancelledPage(language, sourceType, originalPath, path, pageNumber);
      }

      var readPath = path;
      var scale = 1.0;
      final medH = _medianLineHeight(devaRaw);
      if (medH > 0 && medH < smallTextHeight) {
        onProgress?.call('Enlarging small text on device');
        final up = await RegionRetry.upscale(
          pagePath: path,
          medianLineHeight: medH,
          workDir: Directory.systemTemp.path,
        );
        if (up != null) {
          upscaledPath = up.path;
          final bigRaw = await _devaR.processImage(
            InputImage.fromFilePath(up.path),
          );
          if (_score(bigRaw) > _score(devaRaw)) {
            devaRaw = bigRaw;
            readPath = up.path;
            scale = up.factor;
          }
        }
      }

      if (isCancelled?.call() == true) {
        return _cancelledPage(language, sourceType, originalPath, path, pageNumber);
      }
      final latinRaw = await _latinR.processImage(
        readPath == path ? input : InputImage.fromFilePath(readPath),
      );
      if (upscaledPath != null) {
        try {
          await File(upscaledPath).delete();
        } catch (_) {}
        upscaledPath = null;
      }

      final rawBlocks = _serializeRawBlocks(
        language == 'en' ? latinRaw : devaRaw,
        language == 'en' ? 'latin' : 'devanagari',
        1 / scale,
      );

      final deva = _collect(devaRaw, 'devanagari', 1 / scale);
      final latin = _collect(latinRaw, 'latin', 1 / scale);

      final lines = RecognitionFusion.fuse(
        deva: deva,
        latin: latin,
        language: language,
      );
      _flag(lines);
      if (isCancelled?.call() == true) {
        return _cancelledPage(language, sourceType, originalPath, path, pageNumber);
      }
      await _retry(lines, path, language, isCancelled: isCancelled, onProgress: onProgress);
      _finalStatus(lines, strictNumbers: true);

      final order = orderLines(
        [for (final l in lines) l.text],
        deskewBoxes(
          [for (final l in lines) l.box],
          [for (final l in lines) l.corners],
          angles: [for (final l in lines) l.angle],
        ),
      );
      final blocks = <Map<String, dynamic>>[];
      final text = StringBuffer();
      var lineSeq = 0;
      for (var bi = 0; bi < order.groups.length; bi++) {
        final group = order.groups[bi];
        final ls = [for (final i in group) lines[i]];
        final blockText = order.tableLike
            ? ls.map((l) => l.text).join('\t')
            : ls.map((l) => l.text).join('\n');
        if (text.isNotEmpty) text.write(order.tableLike ? '\n' : '\n\n');
        text.write(blockText);
        blocks.add({
          'id': 'p${pageNumber}_b$bi',
          'text': blockText,
          'box': _boxMap(_union(ls.map((l) => l.box))),
          'corners': const [],
          'languages': [language],
          'lines': [
            for (final l in ls) l.toJson(stableId: 'p${pageNumber}_l${lineSeq++}'),
          ],
        });
      }
      final raw = text.toString();
      return OcrPage(
        rawOcrText: raw,
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
        pageNumber: pageNumber,
        status: raw.trim().isEmpty ? 'empty' : 'complete',
        metadataJson: jsonEncode(blocks),
        rawBlocksJson: jsonEncode(rawBlocks),
        imageWidth: dims?.$1,
        imageHeight: dims?.$2,
      );
    } on ArgumentError catch (e) {
      return OcrPage(
        rawOcrText: '',
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
        pageNumber: pageNumber,
        status: 'failed',
        error: e.message?.toString() ?? 'Unsupported OCR request.',
      );
    } on UnsupportedError catch (e) {
      return OcrPage(
        rawOcrText: '',
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
        pageNumber: pageNumber,
        status: 'failed',
        error: e.message ?? 'On-device OCR is not supported on this device.',
      );
    } on FileSystemException {
      return OcrPage(
        rawOcrText: '',
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
        pageNumber: pageNumber,
        status: 'failed',
        error: 'The selected image could not be read from storage. Please select it again.',
      );
    } catch (_) {
      return OcrPage(
        rawOcrText: '',
        language: language,
        sourceType: sourceType,
        originalPath: originalPath,
        recognitionImagePath: path,
        pageNumber: pageNumber,
        status: 'failed',
        error: 'On-device OCR could not read this image. Please try a clearer photo.',
      );
    } finally {
      if (upscaledPath != null) {
        try {
          await File(upscaledPath).delete();
        } catch (_) {}
      }
    }
  }

  static OcrPage _cancelledPage(
    String language,
    String sourceType,
    String originalPath,
    String path,
    int pageNumber,
  ) => OcrPage(
    rawOcrText: '',
    language: language,
    sourceType: sourceType,
    originalPath: originalPath,
    recognitionImagePath: path,
    pageNumber: pageNumber,
    status: 'cancelled',
    error: 'Reading cancelled.',
  );

  static List<Map<String, dynamic>> _serializeRawBlocks(
    RecognizedText t,
    String engine,
    double k,
  ) {
    List<List<num>> pts(List<Point<int>> c) => [
      for (final p in c) <num>[p.x * k, p.y * k],
    ];
    return [
      for (var bi = 0; bi < t.blocks.length; bi++)
        <String, dynamic>{
          'id': 'raw_b$bi',
          'engine': engine,
          'text': t.blocks[bi].text,
          'box': _boxMap(_box(t.blocks[bi].boundingBox, k)),
          'corners': pts(t.blocks[bi].cornerPoints),
          'languages': t.blocks[bi].recognizedLanguages,
          'lineCount': t.blocks[bi].lines.length,
        },
    ];
  }

  static List<RecognizedLineCandidate> _collect(
    RecognizedText t,
    String engine,
    double k,
  ) {
    List<List<num>> pts(List<Point<int>> c) => [
      for (final p in c) <num>[p.x * k, p.y * k],
    ];
    Map<String, double> box(Rect r) => _boxMap(_box(r, k));
    final out = <RecognizedLineCandidate>[];
    for (var bi = 0; bi < t.blocks.length; bi++) {
      final b = t.blocks[bi];
      for (final l in b.lines) {
        if (l.text.trim().isEmpty) continue;
        out.add(
          RecognizedLineCandidate(
            text: normalizeDanda(l.text.trim()),
            mlkitText: l.text,
            box: _box(l.boundingBox, k),
            confidence: l.confidence,
            angle: l.angle,
            corners: pts(l.cornerPoints),
            engine: engine,
            sourceBlockIndex: bi,
            elements: [
              for (final e in l.elements)
                <String, dynamic>{
                  'text': normalizeDanda(e.text),
                  if (normalizeDanda(e.text) != e.text) 'mlkitText': e.text,
                  'box': box(e.boundingBox),
                  'confidence': e.confidence,
                  'angle': e.angle,
                  'corners': pts(e.cornerPoints),
                },
            ],
          ),
        );
      }
    }
    return out;
  }

  static double _medianLineHeight(RecognizedText t) {
    final h = [
      for (final b in t.blocks)
        for (final l in b.lines)
          if (l.boundingBox.height > 0) l.boundingBox.height,
    ]..sort();
    return h.isEmpty ? 0.0 : h[h.length ~/ 2];
  }

  static double _score(RecognizedText t) {
    var s = 0.0;
    for (final b in t.blocks) {
      for (final l in b.lines) {
        s += l.text.trim().length * (l.confidence ?? 0.5);
      }
    }
    return s;
  }

  static void _flag(List<RecognizedLineCandidate> lines) {
    for (final l in lines) {
      final c = l.confidence;
      if (c != null && c > 0 && c < rules.lineConfidence) {
        l.reasons.add(Reason.lowConfidence);
      }
      final lr = lineReasons(l.text);
      l.reasons.addAll(lr.keys);
      for (final e in l.elements) {
        final t = e['text'] as String;
        final conf = (e['confidence'] as num?)?.toDouble();
        final wr = wordReasons(t, conf, rules);
        final inBadNumber =
            (hasDigit(t) || _amPm.hasMatch(t)) &&
            lr.values.any((m) => m.contains(t));
        if (wr.isNotEmpty || inBadNumber) {
          e['suspect'] = true;
          e['reasons'] = [...wr, if (inBadNumber) ...lr.keys];
          l.reasons.addAll(wr);
        }
      }
    }
  }

  static Future<void> _retry(
    List<RecognizedLineCandidate> lines,
    String path,
    String language, {
    bool Function()? isCancelled,
    void Function(String stage)? onProgress,
  }) async {
    final todo = lines.where((l) => l.reasons.isNotEmpty).toList()
      ..sort((a, b) => _priority(b).compareTo(_priority(a)));
    final picked = todo.take(maxRetryLines).toList();
    if (picked.isEmpty) return;
    onProgress?.call('Double-checking unclear text');
    final crops = await RegionRetry.prepare(
      pagePath: path,
      boxes: [for (final l in picked) _boxMap(l.box)],
      workDir: Directory.systemTemp.path,
    );
    try {
      for (var i = 0; i < picked.length && i < crops.length; i++) {
        final crop = crops[i];
        if (isCancelled?.call() == true) {
          continue;
        }
        final line = picked[i];
        if (crop.paths.isEmpty) continue;
        line.retried = true;
        final engines = <TextRecognizer>[
          if (hasDevanagari(line.text) || language != 'en') _devaR,
          if (!hasDevanagari(line.text)) _latinR,
        ];
        for (final p in crop.paths) {
          final input = InputImage.fromFilePath(p);
          for (final r in engines) {
            try {
              final read = _centreLine(await r.processImage(input), crop.height);
              if (read.isNotEmpty) line.reads.add(read);
            } catch (_) {}
          }
        }
      }
    } finally {
      for (final crop in crops) {
        for (final p in crop.paths) {
          try {
            final f = File(p);
            if (await f.exists()) {
              await f.delete();
            }
          } catch (_) {}
        }
      }
    }
  }

  static int _priority(RecognizedLineCandidate l) {
    var p = 0;
    for (final r in l.reasons) {
      p += switch (r) {
        Reason.badTime || Reason.badDate || Reason.mixedDigits => 5,
        Reason.brokenMatra || Reason.mixedScript => 4,
        Reason.digitLetterMix || Reason.enginesDisagree => 3,
        _ => 1,
      };
    }
    return p;
  }

  static String _centreLine(RecognizedText t, int height) {
    final all = [for (final b in t.blocks) ...b.lines];
    if (all.isEmpty) return '';
    final mid = height / 2;
    all.sort(
      (a, b) => (a.boundingBox.center.dy - mid).abs().compareTo(
        (b.boundingBox.center.dy - mid).abs(),
      ),
    );
    final first = all.first.boundingBox;
    final row =
        all
            .where(
              (l) =>
                  (l.boundingBox.center.dy - first.center.dy).abs() <
                  first.height * 0.4,
            )
            .toList()
          ..sort((a, b) => a.boundingBox.left.compareTo(b.boundingBox.left));
    return normalizeDanda(row.map((l) => l.text.trim()).join(' '));
  }

  static void _finalStatus(
    List<RecognizedLineCandidate> lines, {
    required bool strictNumbers,
  }) {
    for (final l in lines) {
      if (l.reasons.isEmpty) {
        l.status = 'ok';
        continue;
      }
      final d = decide(
        l.text,
        l.reads,
        strictNumbers: strictNumbers,
        config: rules,
      );
      l.alternatives = d.alternatives;
      l.suggestion = d.suggestion;
      switch (d.status) {
        case LineStatus.ok:
        case LineStatus.verified:
          l.status = 'verified';
          for (final e in l.elements) {
            e['suspect'] = false;
          }
        case LineStatus.corrected:
          l.status = 'corrected';
          l.setText(d.text);
        case LineStatus.needsCheck:
          l.status = 'needs_check';
          if (!l.elements.any((e) => e['suspect'] == true)) {
            _markDifferences(l);
          }
          for (final e in l.elements) {
            if (e['suspect'] != true) continue;
            e['lineText'] = l.text;
            e['lineSuggestion'] = l.suggestion;
            e['alternatives'] = l.alternatives;
          }
      }
    }
  }

  static void _markDifferences(RecognizedLineCandidate l) {
    final alt = l.alternatives.isEmpty ? null : l.alternatives.first.split(' ');
    var marked = false;
    for (var i = 0; i < l.elements.length; i++) {
      final e = l.elements[i];
      final t = e['text'] as String;
      final low = ((e['confidence'] as num?) ?? 1) < rules.wordConfidence;
      final differs = alt != null && (i >= alt.length || alt[i] != t);
      if (differs || (alt == null && low)) {
        e['suspect'] = true;
        marked = true;
      }
    }
    if (!marked) {
      for (final e in l.elements) {
        e['suspect'] = true;
      }
    }
  }

  static OcrBox _box(Rect r, [double k = 1]) =>
      OcrBox(r.left * k, r.top * k, r.right * k, r.bottom * k);

  static Map<String, double> _boxMap(OcrBox b) => {
    'left': b.left,
    'top': b.top,
    'right': b.right,
    'bottom': b.bottom,
  };

  static OcrBox _union(Iterable<OcrBox> bs) {
    var l = double.infinity, t = double.infinity;
    var r = -double.infinity, b = -double.infinity;
    for (final x in bs) {
      if (x.left < l) l = x.left;
      if (x.top < t) t = x.top;
      if (x.right > r) r = x.right;
      if (x.bottom > b) b = x.bottom;
    }
    return OcrBox(l, t, r, b);
  }
}

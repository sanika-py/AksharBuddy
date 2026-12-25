/// Centralized on-device Android OCR pipeline using Google ML Kit.
///
/// Flow:
///   Image validation -> ML Kit recognition (Latin + Devanagari fusion,
///   small-text upscale, selective retries, baseline reading order) ->
///   MlkitAdapter (geometry preservation + LocalFormatter) -> FormatResult.
///
/// Makes ZERO HTTP requests and does not require a running Flask backend.
library;

import 'dart:io';

import '../../models/format_result.dart';
import '../../models/ocr_document.dart';
import '../api_service.dart';
import '../mlkit_ocr_service.dart';
import 'mlkit_adapter.dart';
import 'ocr_router.dart';

typedef MlkitRecognizeFn = Future<OcrPage> Function({
  required String path,
  required String language,
  required String sourceType,
  required String originalPath,
  bool importantNumbers,
  bool Function()? isCancelled,
  void Function(String stage)? onProgress,
});

class LocalOcrPipeline {
  static const int maxImageBytes = 25 * 1024 * 1024; // 25 MB safety cap
  static MlkitRecognizeFn? debugRecognizerOverride;

  static Future<FormatResult> process({
    required File file,
    required String language,
    required String profile,
    ApiCancellationToken? cancelToken,
    void Function(String stage)? onProgress,
  }) async {
    if (cancelToken?.isCancelled ?? false) {
      throw Exception('Reading cancelled.');
    }
    onProgress?.call('Preparing image on device');

    if (!await file.exists()) {
      throw Exception('This image is no longer available. Please select it again.');
    }
    final size = await file.length();
    if (size == 0) {
      throw Exception('The selected image is empty. Please choose another image.');
    }
    if (size > maxImageBytes) {
      throw Exception(
        'This image is too large to process on device (over 25 MB). Please choose a smaller photo.',
      );
    }
    if (!await OcrRouter.isSupportedImageFile(file)) {
      throw Exception('Unsupported image format. Please choose a PNG, JPG, or WebP image.');
    }
    if (cancelToken?.isCancelled ?? false) {
      throw Exception('Reading cancelled.');
    }

    final recognizer = debugRecognizerOverride ?? _defaultRecognize;
    final OcrPage page;
    try {
      page = await recognizer(
        path: file.path,
        language: language,
        sourceType: 'image',
        originalPath: file.path,
        importantNumbers: true,
        isCancelled: () => cancelToken?.isCancelled ?? false,
        onProgress: onProgress,
      );
    } on FileSystemException {
      throw Exception('This image could not be read from storage. Please select it again.');
    } catch (e) {
      throw Exception(MlkitAdapter.sanitizeErrorMessage(e.toString()));
    }

    if (cancelToken?.isCancelled ?? false) {
      throw Exception('Reading cancelled.');
    }

    onProgress?.call('Formatting reading');
    return MlkitAdapter.toFormatResult(page, profile: profile);
  }

  static Future<OcrPage> _defaultRecognize({
    required String path,
    required String language,
    required String sourceType,
    required String originalPath,
    bool importantNumbers = true,
    bool Function()? isCancelled,
    void Function(String stage)? onProgress,
  }) => MlkitOcrService().recognize(
    path: path,
    language: language,
    sourceType: sourceType,
    originalPath: originalPath,
    importantNumbers: importantNumbers,
    isCancelled: isCancelled,
    onProgress: onProgress,
  );
}

/// Centralized OCR engine routing for AksharBuddy.
///
/// Routes supported Android image inputs (validated via magic bytes, not just
/// filename extension) to on-device Google ML Kit by default, while preserving
/// the existing Flask backend pipeline for PDF, DOCX, TXT, non-Android
/// platforms, and explicit `OCR_ENGINE=legacy` fallback builds.
library;

import 'dart:io';

enum OcrRouteTarget { localMlkit, backendLegacy }

class OcrRouter {
  /// Compile-time feature flag: `--dart-define=OCR_ENGINE=mlkit` (default)
  /// or `--dart-define=OCR_ENGINE=legacy` to revert to the Flask/Tesseract
  /// pipeline without changing any UI.
  static const String configuredEngine = String.fromEnvironment(
    'OCR_ENGINE',
    defaultValue: 'mlkit',
  );

  /// Optional test override for platform/engine checks.
  static bool? debugIsAndroidOverride;
  static String? debugEngineOverride;

  static bool get _isAndroid => debugIsAndroidOverride ?? Platform.isAndroid;
  static String get activeEngine =>
      (debugEngineOverride ?? configuredEngine).trim().toLowerCase();

  static const Set<String> _imageExtensions = {
    'png',
    'jpg',
    'jpeg',
    'webp',
    'bmp',
    'gif',
    'heic',
    'heif',
  };

  static const Set<String> _backendDocumentExtensions = {'pdf', 'docx', 'txt'};

  /// Inspects magic bytes first (handles extensionless camera temp files),
  /// falling back to file extension only if header bytes are unavailable.
  static Future<bool> isSupportedImageFile(File file) async {
    try {
      if (!await file.exists()) return false;
      final raf = await file.open();
      try {
        final header = await raf.read(16);
        if (header.length >= 4) {
          if (_hasImageMagicBytes(header)) return true;
          if (_hasPdfOrZipMagicBytes(header)) return false;
        }
      } finally {
        await raf.close();
      }
    } catch (_) {
      // Fall back to extension inspection below.
    }
    return isImageExtension(file.path);
  }

  static bool _hasImageMagicBytes(List<int> b) {
    // PNG: 89 50 4E 47 0D 0A 1A 0A
    if (b.length >= 8 &&
        b[0] == 0x89 &&
        b[1] == 0x50 &&
        b[2] == 0x4E &&
        b[3] == 0x47) {
      return true;
    }
    // JPEG: FF D8 FF
    if (b.length >= 3 && b[0] == 0xFF && b[1] == 0xD8 && b[2] == 0xFF) {
      return true;
    }
    // WEBP: RIFF....WEBP
    if (b.length >= 12 &&
        b[0] == 0x52 &&
        b[1] == 0x49 &&
        b[2] == 0x46 &&
        b[3] == 0x46 &&
        b[8] == 0x57 &&
        b[9] == 0x45 &&
        b[10] == 0x42 &&
        b[11] == 0x50) {
      return true;
    }
    // BMP: 42 4D
    if (b.length >= 2 && b[0] == 0x42 && b[1] == 0x4D) {
      return true;
    }
    // GIF: GIF87a / GIF89a
    if (b.length >= 6 && b[0] == 0x47 && b[1] == 0x49 && b[2] == 0x46) {
      return true;
    }
    return false;
  }

  static bool _hasPdfOrZipMagicBytes(List<int> b) {
    // PDF: %PDF
    if (b.length >= 4 &&
        b[0] == 0x25 &&
        b[1] == 0x50 &&
        b[2] == 0x44 &&
        b[3] == 0x46) {
      return true;
    }
    // DOCX (ZIP): PK\x03\x04
    if (b.length >= 4 &&
        b[0] == 0x50 &&
        b[1] == 0x4B &&
        b[2] == 0x03 &&
        b[3] == 0x04) {
      return true;
    }
    return false;
  }

  static bool isImageExtension(String path) {
    final ext = _extension(path);
    if (_backendDocumentExtensions.contains(ext)) return false;
    return _imageExtensions.contains(ext);
  }

  static String _extension(String path) {
    final name = path.split(RegExp(r'[\\/]')).last;
    final dot = name.lastIndexOf('.');
    if (dot < 0 || dot == name.length - 1) return '';
    return name.substring(dot + 1).toLowerCase();
  }

  static Future<OcrRouteTarget> resolve(File file) async {
    if (activeEngine == 'legacy') return OcrRouteTarget.backendLegacy;
    if (!_isAndroid) return OcrRouteTarget.backendLegacy;
    if (await isSupportedImageFile(file)) {
      return OcrRouteTarget.localMlkit;
    }
    return OcrRouteTarget.backendLegacy;
  }

  static Future<bool> shouldUseLocalMlkit(File file) async =>
      await resolve(file) == OcrRouteTarget.localMlkit;
}

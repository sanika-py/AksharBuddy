/// Local Dart equivalent of `backend/input_processing/dyslexia_formatter.py`.
///
/// Never changes, translates, simplifies, or rewrites words. Only adjusts
/// visual structure (line wrapping, chunking, or layout preservation) and
/// returns the exact reading profile parameters expected by `FormatResult`.
library;

import '../../models/format_result.dart';

class DyslexiaProfileConfig {
  final String profile;
  final String recommendedFont;
  final double fontSize;
  final double lineHeight;
  final double letterSpacing;
  final double wordSpacing;
  final double paragraphSpacing;
  final int sentencesPerChunk;
  final int wordsPerLine;

  const DyslexiaProfileConfig({
    required this.profile,
    required this.recommendedFont,
    required this.fontSize,
    required this.lineHeight,
    required this.letterSpacing,
    required this.wordSpacing,
    required this.paragraphSpacing,
    required this.sentencesPerChunk,
    required this.wordsPerLine,
  });
}

class LocalFormatter {
  static const String defaultProfile = 'moderate';

  static const Map<String, DyslexiaProfileConfig> profiles = {
    'mild': DyslexiaProfileConfig(
      profile: 'mild',
      recommendedFont: 'Lexend',
      fontSize: 18.0,
      lineHeight: 1.6,
      letterSpacing: 0.5,
      wordSpacing: 2.0,
      paragraphSpacing: 12.0,
      sentencesPerChunk: 3,
      wordsPerLine: 12,
    ),
    'moderate': DyslexiaProfileConfig(
      profile: 'moderate',
      recommendedFont: 'Lexend',
      fontSize: 20.0,
      lineHeight: 1.8,
      letterSpacing: 1.0,
      wordSpacing: 4.0,
      paragraphSpacing: 16.0,
      sentencesPerChunk: 2,
      wordsPerLine: 10,
    ),
    'severe': DyslexiaProfileConfig(
      profile: 'severe',
      recommendedFont: 'Lexend',
      fontSize: 22.0,
      lineHeight: 2.0,
      letterSpacing: 1.5,
      wordSpacing: 6.0,
      paragraphSpacing: 20.0,
      sentencesPerChunk: 1,
      wordsPerLine: 8,
    ),
  };

  static final RegExp _abbrev = RegExp(
    r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|vs|Fig|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec|'
    r'St|Ave|Blvd|Dept|approx|est|govt|no|vol|pp)\.'
    r'|\b\d+\.'
    r'|\b[A-Z]\.',
    caseSensitive: false,
  );

  static final RegExp _sentenceSplit = RegExp(r'(?<=[.!?।॥])\s+');

  static DyslexiaProfileConfig profileFor(String? profileName) {
    final key = (profileName ?? defaultProfile).trim().toLowerCase();
    return profiles[key] ?? profiles[defaultProfile]!;
  }

  /// Formats raw text locally without modifying any words.
  static String formatText(String rawText, {String profile = defaultProfile}) {
    final cfg = profileFor(profile);
    final trimmed = rawText.trim();
    if (trimmed.isEmpty) return '';
    if (trimmed.contains('\n')) {
      return _preserveLayout(trimmed);
    }
    final sentences = _splitSentences(trimmed);
    if (sentences.isEmpty) return trimmed;
    return _buildFormatted(sentences, cfg.sentencesPerChunk, cfg.wordsPerLine);
  }

  /// Produces a complete [FormatResult] locally with zero network calls.
  static FormatResult formatToResult({
    required String rawText,
    String profile = defaultProfile,
    String sourceType = 'image',
    Map<String, dynamic>? structuredContent,
    OcrMetadata? ocrMetadata,
    Map<String, dynamic>? ocrGeometry,
  }) {
    final cfg = profileFor(profile);
    final formatted = formatText(rawText, profile: cfg.profile);
    return FormatResult(
      processedText: formatted,
      profile: cfg.profile,
      fontSize: cfg.fontSize,
      lineHeight: cfg.lineHeight,
      letterSpacing: cfg.letterSpacing,
      wordSpacing: cfg.wordSpacing,
      paragraphSpacing: cfg.paragraphSpacing,
      recommendedFont: cfg.recommendedFont,
      sourceType: sourceType,
      originalText: rawText,
      structuredContent: structuredContent,
      ocrMetadata: ocrMetadata,
      ocrGeometry: ocrGeometry,
    );
  }

  static List<String> _splitSentences(String text) {
    final flat = text
        .replaceAll(RegExp(r'[ \t]+'), ' ')
        .replaceAll(RegExp(r'\n+'), ' ')
        .trim();
    const placeholder = '\u0000';
    final masked = flat.replaceAllMapped(
      _abbrev,
      (m) => m.group(0)!.replaceAll('.', placeholder),
    );
    return masked
        .split(_sentenceSplit)
        .map((part) => part.replaceAll(placeholder, '.').trim())
        .where((s) => s.isNotEmpty)
        .toList();
  }

  static String _wrapSentence(String sentence, int wordsPerLine) {
    final words = sentence.split(RegExp(r'\s+')).where((w) => w.isNotEmpty).toList();
    if (words.length <= wordsPerLine) return sentence;
    final lines = <String>[];
    for (var i = 0; i < words.length; i += wordsPerLine) {
      final end = (i + wordsPerLine < words.length)
          ? i + wordsPerLine
          : words.length;
      lines.add(words.sublist(i, end).join(' '));
    }
    return lines.join('\n');
  }

  static String _buildFormatted(
    List<String> sentences,
    int sentencesPerChunk,
    int wordsPerLine,
  ) {
    final chunks = <String>[];
    for (var i = 0; i < sentences.length; i += sentencesPerChunk) {
      final end = (i + sentencesPerChunk < sentences.length)
          ? i + sentencesPerChunk
          : sentences.length;
      final group = sentences.sublist(i, end);
      final wrapped = [for (final s in group) _wrapSentence(s, wordsPerLine)];
      chunks.add(wrapped.join('\n'));
    }
    return chunks.join('\n\n');
  }

  static String _preserveLayout(String rawText) {
    final lines = rawText.split('\n');
    final output = <String>[];
    var previousBlank = false;
    for (final line in lines) {
      final cleaned = line.trimRight();
      if (cleaned.trim().isEmpty) {
        if (output.isNotEmpty && !previousBlank) {
          output.add('');
        }
        previousBlank = true;
        continue;
      }
      output.add(cleaned);
      previousBlank = false;
    }
    return output.join('\n').trim();
  }
}

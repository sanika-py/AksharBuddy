/// Adapts a universal [LayoutDocument] into:
///   1. AksharBuddy's backward-compatible `structuredContent` map (safe for
///      both `StructuredContentView` and `/api/simplify-text`).
///   2. Accessible reading text and TTS speech text strictly matching the
///      reconstructed reading order.
library;

import '../../models/layout/layout_models.dart';

class StructuredContentAdapter {
  /// Converts [doc] to AksharBuddy's `structuredContent` block schema.
  /// Contains zero local file paths or raw private metadata.
  static Map<String, dynamic>? toStructuredContent(LayoutDocument doc) {
    if (doc.regions.isEmpty) return null;
    final blocks = <Map<String, dynamic>>[];

    for (final region in doc.regions) {
      switch (region.type) {
        case RegionType.table:
          final t = region.table;
          if (t != null && t.headers.isNotEmpty) {
            blocks.add({
              'id': region.id,
              'type': 'table',
              'headers': t.headers,
              'rows': t.rows,
            });
          } else {
            blocks.add({
              'id': region.id,
              'type': 'paragraph',
              'text': region.text,
            });
          }
        case RegionType.column:
          if (region.children.isNotEmpty) {
            blocks.add({
              'id': region.id,
              'type': 'columns',
              'columns': [
                for (final col in region.children)
                  col.text
                      .split('\n')
                      .map((l) => l.trim())
                      .where((l) => l.isNotEmpty)
                      .toList(),
              ],
            });
          } else {
            blocks.add({
              'id': region.id,
              'type': 'paragraph',
              'text': region.text,
            });
          }
        case RegionType.heading:
        case RegionType.subheading:
          blocks.add({
            'id': region.id,
            'type': 'section',
            'title': region.text,
            'lines': const <String>[],
            'alignment': region.alignment.name,
            'level': region.type == RegionType.heading ? 1 : 2,
          });
        case RegionType.centeredGroup:
          blocks.add({
            'id': region.id,
            'type': 'centered_group',
            'lines': region.text
                .split('\n')
                .map((l) => l.trim())
                .where((l) => l.isNotEmpty)
                .toList(),
          });
        case RegionType.keyValueGroup:
          blocks.add({
            'id': region.id,
            'type': 'key_value',
            'items': region.keyValues ?? const <Map<String, String>>[],
          });
        case RegionType.list:
          blocks.add({
            'id': region.id,
            'type': 'list',
            'items': region.text
                .split('\n')
                .map((l) => l.trim())
                .where((l) => l.isNotEmpty)
                .toList(),
          });
        case RegionType.footerGroup:
          blocks.add({
            'id': region.id,
            'type': 'footer_group',
            'alignment': region.alignment.name,
            'lines': region.text
                .split('\n')
                .map((l) => l.trim())
                .where((l) => l.isNotEmpty)
                .toList(),
          });
        case RegionType.paragraph:
        case RegionType.unknown:
          blocks.add({
            'id': region.id,
            'type': 'paragraph',
            'text': region.text,
          });
      }
    }

    if (blocks.isEmpty) return null;
    return {
      'version': 2,
      'engine': 'google_mlkit_layout_v2',
      'blocks': blocks,
    };
  }
}

class AccessibleTextBuilder {
  /// Builds clean, human-readable text following the exact reconstructed
  /// reading order (tables row-by-row, columns top-to-bottom within each
  /// column, footer groups kept intact).
  static String build(LayoutDocument doc) {
    if (doc.regions.isEmpty) return '';
    final parts = <String>[];
    for (final region in doc.regions) {
      switch (region.type) {
        case RegionType.table:
          final t = region.table;
          if (t != null) {
            final rowStrings = <String>[
              t.headers.join(' | '),
              for (final row in t.rows) row.join(' | '),
            ];
            parts.add(rowStrings.join('\n'));
          } else {
            parts.add(region.text);
          }
        case RegionType.column:
          if (region.children.isNotEmpty) {
            parts.add(region.children.map((c) => c.text).join('\n\n'));
          } else {
            parts.add(region.text);
          }
        default:
          parts.add(region.text);
      }
    }
    return parts.where((p) => p.trim().isNotEmpty).join('\n\n');
  }
}

class SpeechTextBuilder {
  /// Builds TTS-friendly text in the exact same reading order as
  /// [AccessibleTextBuilder], turning table pipes into natural pauses.
  static String build(LayoutDocument doc) {
    final text = AccessibleTextBuilder.build(doc);
    return text.replaceAll(' | ', ', ');
  }
}

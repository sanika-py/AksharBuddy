/// Phase P Edit Reconciliation Layer.
///
/// Reconciles user edits from `OcrReviewScreen` back into a reconstructed
/// `LayoutDocument` so single-word, spelling, name, and numeric corrections
/// preserve unaffected region IDs, coordinates, tables, and headings.
///
/// If an edit extensively restructures the document and cannot be safely
/// mapped back to original blocks, returns a conservative reflowed result
/// with the complete user-reviewed text — never showing stale OCR text.
library;

import '../../models/layout/layout_models.dart';
import 'structured_content_adapter.dart';

class ReconciledEdit {
  final String authoritativeText;
  final LayoutDocument? updatedLayout;
  final Map<String, dynamic>? updatedStructuredContent;
  final bool structurePreserved;

  const ReconciledEdit({
    required this.authoritativeText,
    this.updatedLayout,
    this.updatedStructuredContent,
    required this.structurePreserved,
  });
}

class EditReconciler {
  static ReconciledEdit reconcile({
    required String reviewedText,
    required LayoutDocument? originalLayout,
  }) {
    final cleanReviewed = reviewedText.trim();
    if (originalLayout == null || originalLayout.regions.isEmpty) {
      return ReconciledEdit(
        authoritativeText: cleanReviewed,
        structurePreserved: false,
      );
    }

    final originalAccessible = AccessibleTextBuilder.build(originalLayout).trim();
    if (cleanReviewed == originalAccessible) {
      return ReconciledEdit(
        authoritativeText: cleanReviewed,
        updatedLayout: originalLayout,
        updatedStructuredContent: StructuredContentAdapter.toStructuredContent(
          originalLayout,
        ),
        structurePreserved: true,
      );
    }

    // Attempt block-by-block reconciliation by double-newline paragraphs.
    final origBlocks = originalAccessible.split(RegExp(r'\n\s*\n'));
    final revBlocks = cleanReviewed.split(RegExp(r'\n\s*\n'));

    // Also flatten column children when counting top-level accessible blocks.
    final flatRegions = <LayoutRegion>[];
    for (final r in originalLayout.regions) {
      if (r.type == RegionType.column && r.children.isNotEmpty) {
        flatRegions.addAll(r.children);
      } else {
        flatRegions.add(r);
      }
    }

    if (revBlocks.length != origBlocks.length ||
        revBlocks.length != flatRegions.length) {
      // Extensive structural edit: user text is authoritative; do not force
      // stale layout blocks onto mismatched content.
      return ReconciledEdit(
        authoritativeText: cleanReviewed,
        structurePreserved: false,
      );
    }

    // Map each updated block back into its corresponding region (preserving
    // unaffected region IDs, coordinates, alignment, and table grids).
    var cursor = 0;
    final updatedRegions = <LayoutRegion>[];
    for (final r in originalLayout.regions) {
      if (r.type == RegionType.column && r.children.isNotEmpty) {
        final newChildren = <LayoutRegion>[];
        for (final c in r.children) {
          newChildren.add(c.copyWith(text: revBlocks[cursor++].trim()));
        }
        updatedRegions.add(
          r.copyWith(
            text: newChildren.map((c) => c.text).join('\n\n'),
            children: newChildren,
          ),
        );
      } else if (r.type == RegionType.table && r.table != null) {
        final editedBlock = revBlocks[cursor++].trim();
        final editedLines = editedBlock.split('\n');
        final t = r.table!;
        if (editedLines.length == t.rowCount) {
          final parsedRows = editedLines
              .map((line) => line.split('|').map((c) => c.trim()).toList())
              .toList();
          if (parsedRows.every((row) => row.length == t.colCount)) {
            final newTable = LayoutTable(
              rowCount: t.rowCount,
              colCount: t.colCount,
              headers: parsedRows.first,
              rows: parsedRows.sublist(1),
              cells: t.cells,
              columnAnchors: t.columnAnchors,
            );
            updatedRegions.add(r.copyWith(text: editedBlock, table: newTable));
            continue;
          }
        }
        // Table dimensions changed by user: fall back conservatively.
        return ReconciledEdit(
          authoritativeText: cleanReviewed,
          structurePreserved: false,
        );
      } else {
        updatedRegions.add(r.copyWith(text: revBlocks[cursor++].trim()));
      }
    }

    final updatedDoc = LayoutDocument(
      schemaVersion: originalLayout.schemaVersion,
      pageWidth: originalLayout.pageWidth,
      pageHeight: originalLayout.pageHeight,
      language: originalLayout.language,
      sourceWords: originalLayout.sourceWords,
      lines: originalLayout.lines,
      regions: updatedRegions,
      relationships: originalLayout.relationships,
      readingOrder: originalLayout.readingOrder,
      diagnostics: originalLayout.diagnostics,
    );

    return ReconciledEdit(
      authoritativeText: cleanReviewed,
      updatedLayout: updatedDoc,
      updatedStructuredContent: StructuredContentAdapter.toStructuredContent(
        updatedDoc,
      ),
      structurePreserved: true,
    );
  }
}

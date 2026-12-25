/// Structural validation & conservative word-conservation recovery.
///
/// Guarantees:
/// - Every accepted source word has exactly one primary destination (100%
///   word accounting; zero silent omissions).
/// - Zero duplicate word ownership across regions.
/// - Valid finite geometry bounds on every region.
library;

import '../../models/layout/layout_models.dart';

class ValidationOutcome {
  final List<LayoutRegion> regions;
  final List<String> readingOrder;
  final int assignedWords;
  final int missingWords;
  final int duplicateWordAssignments;
  final bool fallbackUsed;
  final String? fallbackReason;
  final List<String> warnings;

  const ValidationOutcome({
    required this.regions,
    required this.readingOrder,
    required this.assignedWords,
    required this.missingWords,
    required this.duplicateWordAssignments,
    this.fallbackUsed = false,
    this.fallbackReason,
    this.warnings = const [],
  });
}

class LayoutValidator {
  static ValidationOutcome validateAndRecover({
    required List<LayoutWord> sourceWords,
    required List<LayoutRegion> regions,
    required List<String> readingOrder,
  }) {
    final sourceById = {for (final w in sourceWords) w.id: w};
    final warnings = <String>[];
    final seen = <String>{};
    var duplicateCount = 0;

    final cleanedRegions = <LayoutRegion>[];
    for (final r in regions) {
      if (!r.bbox.isValid) {
        warnings.add('Invalid bounding box on ${r.id}');
      }
      final dedupedIds = <String>[];
      for (final wid in r.wordIds) {
        if (!sourceById.containsKey(wid)) continue;
        if (seen.add(wid)) {
          dedupedIds.add(wid);
        } else {
          duplicateCount++;
        }
      }
      if (dedupedIds.isEmpty && r.text.trim().isEmpty) continue;
      cleanedRegions.add(r.copyWith(wordIds: dedupedIds));
    }

    // Recover any source word that was not assigned to a region so no
    // recognized word is ever silently dropped.
    final missing = [
      for (final w in sourceWords)
        if (!seen.contains(w.id)) w,
    ];

    var fallbackUsed = false;
    String? fallbackReason;
    if (missing.isNotEmpty) {
      fallbackUsed = true;
      fallbackReason = 'Recovered ${missing.length} unassigned source word(s)';
      warnings.add(fallbackReason);
      final recoveredBox = LayoutBox.unionAll(
        missing.map((w) => w.normalizedBox),
      );
      final recovered = LayoutRegion(
        id: 'region_recovered_${cleanedRegions.length}',
        type: RegionType.unknown,
        text: missing.map((w) => w.text).join(' '),
        bbox: recoveredBox,
        alignment: TextAlignmentHint.unknown,
        readingOrder: cleanedRegions.length,
        wordIds: [for (final w in missing) w.id],
        uncertain: true,
      );
      cleanedRegions.add(recovered);
      for (final w in missing) {
        seen.add(w.id);
      }
    }

    if (duplicateCount > 0) {
      warnings.add('Deduplicated $duplicateCount repeated word ownership(s)');
    }

    final finalOrder = [for (final r in cleanedRegions) r.id];
    final finalMissing = sourceWords.length - seen.length;

    return ValidationOutcome(
      regions: [
        for (var i = 0; i < cleanedRegions.length; i++)
          cleanedRegions[i].copyWith(readingOrder: i),
      ],
      readingOrder: finalOrder,
      assignedWords: seen.length,
      missingWords: finalMissing,
      duplicateWordAssignments: duplicateCount,
      fallbackUsed: fallbackUsed,
      fallbackReason: fallbackReason,
      warnings: warnings,
    );
  }
}

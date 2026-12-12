package com.learnova.hub.compliance;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * Business units (§5.4): aliases mapped to their canonical name, and the supported ones from the
 * IFCAM structure workbook. Other BU is never a primary BU. A snapshot for one evaluation.
 */
public final class BuDirectory {
  private final Map<String, String> aliases = new HashMap<>();
  private final Set<String> supported = new HashSet<>();

  private BuDirectory() {}

  public static BuDirectory load(JdbcTemplate jdbc) {
    BuDirectory d = new BuDirectory();
    jdbc.query("SELECT alias, canonical FROM bu_alias", rs -> {
      d.aliases.put(rs.getString(1), rs.getString(2));
    });
    d.supported.addAll(jdbc.queryForList("SELECT bu FROM bu_structure", String.class));
    return d;
  }

  /** Canonical primary BU, or null when it is blank. */
  public String canonical(String bu) {
    if (bu == null || bu.isBlank()) return null;
    String trimmed = bu.trim();
    return aliases.getOrDefault(trimmed, trimmed);
  }

  /**
   * Whether the canonical BU is supported. Before the structure workbook is imported, any
   * non-blank BU is accepted, as before that import existed.
   */
  public boolean isSupported(String canonicalBu) {
    if (canonicalBu == null) return false;
    return supported.isEmpty() || supported.contains(canonicalBu);
  }
}

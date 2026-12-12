package com.learnova.hub.ingestion;

import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * Identity resolution by email (§5.3): trimmed and lowercased, against the HR emails of the
 * current register and the historical aliases (contract history and movements). Never by name.
 * Secondary identifiers, such as employee codes, only corroborate.
 */
public final class IdentityIndex {
  public enum Resolution { MATCHED, UNMATCHED, CONFLICT }

  public record Match(Long personId, Resolution resolution) {
    boolean resolved() {
      return resolution == Resolution.MATCHED;
    }
  }

  private final Map<String, Set<Long>> byEmail = new HashMap<>();
  private final Map<Long, String> codes = new HashMap<>();
  // Current and earlier codes: contract history and codes replaced by movements.
  private final Map<Long, Set<String>> knownCodes = new HashMap<>();

  private IdentityIndex() {}

  /** A snapshot of the current register. Build it after HR, history and movements. */
  public static IdentityIndex load(JdbcTemplate jdbc, boolean withAliases) {
    IdentityIndex index = new IdentityIndex();
    jdbc.query("SELECT id, learnova_code, email_learnova, email, client_email FROM person", rs -> {
      long id = rs.getLong(1);
      index.codes.put(id, rs.getString(2));
      index.addCode(id, rs.getString(2));
      for (int column = 3; column <= 5; column++) index.add(rs.getString(column), id);
    });
    jdbc.query("""
        SELECT person_id, internal_code, external_code FROM person_history
        WHERE person_id IS NOT NULL
        UNION ALL
        SELECT person_id, code_before, NULL FROM movement_applied WHERE person_id IS NOT NULL
        """, rs -> {
      index.addCode(rs.getLong(1), rs.getString(2));
      index.addCode(rs.getLong(1), rs.getString(3));
    });
    if (withAliases) {
      jdbc.query("SELECT person_id, email FROM email_alias", rs -> {
        index.add(rs.getString(2), rs.getLong(1));
      });
    }
    return index;
  }

  private void add(String email, long personId) {
    String key = Values.email(email);
    if (key != null) byEmail.computeIfAbsent(key, k -> new HashSet<>()).add(personId);
  }

  public Match resolve(String rawEmail) {
    String key = Values.email(rawEmail);
    Set<Long> ids = key == null ? Set.of() : byEmail.getOrDefault(key, Set.of());
    if (ids.isEmpty()) return new Match(null, Resolution.UNMATCHED);
    if (ids.size() > 1) return new Match(null, Resolution.CONFLICT);
    return new Match(ids.iterator().next(), Resolution.MATCHED);
  }

  private void addCode(long personId, String code) {
    if (code != null && !code.isBlank()) {
      knownCodes.computeIfAbsent(personId, k -> new HashSet<>()).add(code.trim());
    }
  }

  /** Whether a provider's code is the person's current or an earlier code. */
  public boolean isKnownCode(long personId, String code) {
    return knownCodes.getOrDefault(personId, Set.of()).contains(code.trim());
  }

  public String codeOf(long personId) {
    return codes.get(personId);
  }
}

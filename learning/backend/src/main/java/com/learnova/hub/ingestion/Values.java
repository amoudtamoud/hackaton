package com.learnova.hub.ingestion;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.Locale;
import java.util.Map;
import org.apache.commons.csv.CSVRecord;

/**
 * Parsing of source values. A blank value is missing (null), never zero; a value that cannot be
 * read is also null, and the caller records a diagnostic.
 */
public final class Values {
  private static final DateTimeFormatter DMY = DateTimeFormatter.ofPattern("dd/MM/yyyy");
  private static final DateTimeFormatter DMY_TIME = DateTimeFormatter.ofPattern("dd/MM/yyyy HH:mm");
  // LinkedIn exports, such as "10/23/26, 8:18 AM".
  private static final DateTimeFormatter US_SHORT =
      DateTimeFormatter.ofPattern("M/d/yy, h:mm a", Locale.ENGLISH);

  private Values() {}

  /** Trimmed text, or null when blank or absent from the file. */
  public static String text(CSVRecord r, String column) {
    if (!r.isMapped(column) || !r.isSet(column)) return null;
    String v = r.get(column).trim();
    return v.isEmpty() ? null : v;
  }

  public static String email(String raw) {
    return raw == null || raw.isBlank() ? null : raw.trim().toLowerCase(Locale.ROOT);
  }

  /** ISO date, also with a time part ("2019-12-03 00:00:00"). */
  public static LocalDate isoDate(String s) {
    if (s == null) return null;
    try {
      return LocalDate.parse(s.length() >= 10 ? s.substring(0, 10) : s);
    } catch (DateTimeParseException e) {
      return null;
    }
  }

  /** dd/MM/yyyy, or dd/MM/yyyy HH:mm reduced to its date. */
  public static LocalDate dmyDate(String s) {
    if (s == null) return null;
    try {
      return s.length() > 10 ? LocalDateTime.parse(s, DMY_TIME).toLocalDate() : LocalDate.parse(s, DMY);
    } catch (DateTimeParseException e) {
      return null;
    }
  }

  public static LocalDate usShortDate(String s) {
    if (s == null) return null;
    try {
      return LocalDateTime.parse(s.replace(' ', ' '), US_SHORT).toLocalDate();
    } catch (DateTimeParseException e) {
      return null;
    }
  }

  /** A decimal with a dot separator; "100%" gives 100. */
  public static BigDecimal decimal(String s) {
    if (s == null) return null;
    String v = s.endsWith("%") ? s.substring(0, s.length() - 1).trim() : s;
    try {
      return new BigDecimal(v);
    } catch (NumberFormatException e) {
      return null;
    }
  }

  /** True, False or blank, as in the complementary datasets. */
  public static Boolean bool(String s) {
    if (s == null) return null;
    return switch (s.toLowerCase(Locale.ROOT)) {
      case "true", "yes", "1" -> Boolean.TRUE;
      case "false", "no", "0" -> Boolean.FALSE;
      default -> null;
    };
  }

  public static java.sql.Date sql(LocalDate d) {
    return d == null ? null : java.sql.Date.valueOf(d);
  }

  public static java.sql.Timestamp startOf(LocalDate d) {
    return d == null ? null : java.sql.Timestamp.valueOf(d.atStartOfDay());
  }

  public static Map<String, String> row(CSVRecord r) {
    return r.toMap();
  }
}

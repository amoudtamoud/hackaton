package com.learnova.hub.ingestion;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.Map;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * One import of one file. It counts what happened to the source rows and records diagnostics
 * against the run, so that repeated initializations keep their history.
 *
 * <ul>
 *   <li>imported: stored or updated (unresolved rows included: they stay in history).</li>
 *   <li>unresolved: stored, but the person or a referenced record could not be identified.</li>
 *   <li>excluded: stored, but left out of current indicators (no usable date, invalid value).</li>
 *   <li>rejected: not stored, because a required value is missing; always with a diagnostic.</li>
 * </ul>
 */
public final class ImportRun {
  private static final ObjectMapper JSON = new ObjectMapper();

  private final JdbcTemplate jdbc;
  private final long id;
  private final String file;
  int sourceRows;
  int imported;
  int unresolved;
  int excluded;
  int rejected;
  int diagnostics;

  private ImportRun(JdbcTemplate jdbc, long id, String file) {
    this.jdbc = jdbc;
    this.id = id;
    this.file = file;
  }

  public static ImportRun start(JdbcTemplate jdbc, String file) {
    Long id = jdbc.queryForObject(
        "INSERT INTO import_run(file_name) VALUES (?) RETURNING id", Long.class, file);
    return new ImportRun(jdbc, id, file);
  }

  public void countRow() {
    sourceRows++;
  }

  public void importRow() {
    imported++;
  }

  /** Stored, but its person or a referenced record could not be identified. */
  public void unresolveRow() {
    imported++;
    unresolved++;
  }

  /** Stored, but left out of current indicators. */
  public void excludeRow() {
    excluded++;
  }

  /** Not stored: a required value is missing. */
  public void rejectRow() {
    rejected++;
  }

  public String file() {
    return file;
  }

  public void warn(String code, String message, Integer row, Map<String, ?> details) {
    emit("warn", code, message, row, details);
  }

  public void info(String code, String message, Integer row, Map<String, ?> details) {
    emit("info", code, message, row, details);
  }

  public void error(String code, String message, Integer row, Map<String, ?> details) {
    emit("error", code, message, row, details);
  }

  private void emit(String severity, String code, String message, Integer row, Map<String, ?> details) {
    diagnostics++;
    jdbc.update(
        "INSERT INTO diagnostic(import_run_id, file_name, row_number, severity, code, message, details)"
            + " VALUES (?,?,?,?,?,?,?)",
        id, file, row, severity, code, message, details == null ? null : write(details));
  }

  public Summary finish() {
    jdbc.update(
        "UPDATE import_run SET finished_at = now(), status = 'done', record_count = ?, source_rows = ?,"
            + " imported_rows = ?, unresolved_rows = ?, excluded_rows = ? WHERE id = ?",
        imported, sourceRows, imported, unresolved, excluded, id);
    return new Summary(file, sourceRows, imported, unresolved, excluded, rejected, diagnostics);
  }

  private static String write(Map<String, ?> details) {
    try {
      return JSON.writeValueAsString(details);
    } catch (JsonProcessingException e) {
      return "{}";
    }
  }

  /** What happened to the rows of one file. */
  public record Summary(
      String file, int sourceRows, int imported, int unresolved, int excluded, int rejected,
      int diagnostics) {}
}

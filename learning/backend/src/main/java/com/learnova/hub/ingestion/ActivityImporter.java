package com.learnova.hub.ingestion;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.math.BigDecimal;
import java.math.RoundingMode;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;
import org.apache.commons.csv.CSVRecord;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Learning activity of the four providers (§4, §5.7, §5.8) into {@code learning_activity}.
 *
 * <p>Every source row is kept, under the key {@code source:file#row}, whether or not its person
 * is identified: unidentified rows stay in the provider history and are left out of current
 * indicators. Missing hours stay null, never zero. Completion needs a completion date or a full
 * completion, as each provider defines it.
 */
@Service
public class ActivityImporter {
  public static final String IFCAM = "20261118_Extract_IFCAM - Copia.csv";
  public static final String LINKEDIN = "LinkedIn_LearnerDetail_30Sep2026-31Oct2026.csv";
  public static final String PLURALSIGHT = "Pluralsight_CourseSummary_202610.csv";
  public static final String SUPPLEMENTARY = "Supplementary_Learning_Activity.csv";

  private static final BigDecimal HUNDRED = BigDecimal.valueOf(100);
  private static final BigDecimal SIXTY = BigDecimal.valueOf(60);

  private final JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();

  public ActivityImporter(JdbcTemplate jdbc) {
    this.jdbc = jdbc;
  }

  /** One normalized activity row. */
  private record Activity(
      String source, String file, int row, String recordId, String email,
      String providerContentId, String title, String courseId, LocalDate start,
      LocalDate lastAccess, LocalDate registrationStart, LocalDate registrationEnd,
      LocalDate completedOn, boolean completed, Boolean success, BigDecimal progress,
      BigDecimal hours, String requestId, LocalDate activityDate, Map<String, String> payload) {}

  public ImportRun.Summary importIfcam(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, IFCAM);
    Map<String, String> courses = courses("IFCAM");
    Set<String> reportedConflicts = new HashSet<>();
    try (CsvReader rdr = new CsvReader(dir.resolve(IFCAM), ';')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.countRow();
        String email = Values.email(first(Values.text(r, "Email address"), Values.text(r, "ID")));
        String grouping = Values.text(r, "Grouping code");
        LocalDate completion = Values.dmyDate(Values.text(r, "Date de la première complétude"));
        if (completion == null) completion = Values.dmyDate(Values.text(r, "1ère complétude"));
        String successText = Values.text(r, "Success");
        Boolean success = successText == null ? null : "yes".equalsIgnoreCase(successText);
        if (Boolean.TRUE.equals(success) && completion == null) {
          run.warn("ifcam.success_without_completion",
              "Success is Yes but there is no completion date: not completed", row,
              Map.of("course", String.valueOf(grouping)));
        }
        BigDecimal hours = null;
        String minutes = Values.text(r, "Temps passé (min)");
        if (minutes != null) {
          if (minutes.matches("\\d{1,3}(,\\d{3})+")) {
            run.warn("ifcam.minutes_thousands_separator",
                "Minutes with a thousands separator were read without it", row,
                Map.of("value", minutes));
            minutes = minutes.replace(",", "");
          }
          BigDecimal value = Values.decimal(minutes);
          if (value == null || value.signum() < 0) {
            run.warn("ifcam.invalid_minutes", "Time spent is not a valid number; left unknown", row,
                Map.of("value", minutes));
          } else {
            hours = value.divide(SIXTY, 12, RoundingMode.HALF_UP);
          }
        }
        LocalDate lastAccess = Values.dmyDate(Values.text(r, "Dernier accès"));
        LocalDate regStart = Values.dmyDate(Values.text(r, "Start of registration"));
        Activity a = new Activity("IFCAM", IFCAM, row, null, email, grouping,
            Values.text(r, "Formation"), courses.get(grouping), regStart, lastAccess, regStart,
            Values.dmyDate(Values.text(r, "End of registration")), completion, completion != null,
            success, Values.decimal(Values.text(r, "Progression %")), hours, null,
            first(lastAccess, completion, regStart), r.toMap());
        IdentityIndex.Match match = store(run, a, identity);
        // Codes only corroborate: a different code never changes the person.
        String code = Values.text(r, "Employee code");
        if (match.resolved() && code != null && !identity.isKnownCode(match.personId(), code)
            && reportedConflicts.add(email)) {
          run.warn("identity.code_conflict", "The provider's employee code differs from HR; linked"
              + " by email", row, Map.of("providerCode", code,
                  "hrCode", String.valueOf(identity.codeOf(match.personId()))));
        }
      }
    }
    return run.finish();
  }

  public ImportRun.Summary importLinkedIn(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, LINKEDIN);
    Map<String, String> courses = courses("LinkedIn");
    try (CsvReader rdr = new CsvReader(dir.resolve(LINKEDIN), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.countRow();
        String content = Values.text(r, "Content ID");
        BigDecimal progress = Values.decimal(Values.text(r, "Percent Completed"));
        LocalDate started = Values.usShortDate(Values.text(r, "Started (PST/PDT)"));
        LocalDate lastViewed = Values.usShortDate(Values.text(r, "Last Viewed During Time Range (PST/PDT)"));
        LocalDate completedAt = Values.usShortDate(Values.text(r, "Completed At (PST/PDT)"));
        boolean full = progress != null && progress.compareTo(HUNDRED) == 0;
        boolean completed = completedAt != null || full;
        LocalDate completedOn = completedAt != null ? completedAt : full ? lastViewed : null;
        Activity a = new Activity("LinkedIn", LINKEDIN, row, Values.text(r, "Unique User ID"),
            Values.email(Values.text(r, "Email")), content, Values.text(r, "Content Name"),
            courses.get(content), started, lastViewed, null, null, completedOn, completed, null,
            progress, Values.decimal(Values.text(
                r, "Hours Viewed (LinkedIn Learning and Organization Content Only)")),
            null, first(lastViewed, completedAt, started), r.toMap());
        store(run, a, identity);
      }
    }
    return run.finish();
  }

  public ImportRun.Summary importPluralsight(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, PLURALSIGHT);
    Map<String, String> courses = courses("Pluralsight");
    try (CsvReader rdr = new CsvReader(dir.resolve(PLURALSIGHT), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.countRow();
        String content = Values.text(r, "ContentId");
        BigDecimal raw = Values.decimal(Values.text(r, "CompletionPercentage"));
        if (raw != null && (raw.signum() < 0 || raw.compareTo(BigDecimal.ONE) > 0)) {
          run.warn("pluralsight.invalid_completion", "Completion outside 0 to 1; left unknown", row,
              Map.of("value", raw.toPlainString()));
          raw = null;
        }
        LocalDate lastView = Values.isoDate(Values.text(r, "LastViewDate"));
        boolean completed = raw != null && raw.compareTo(BigDecimal.ONE) == 0;
        // Hours are the observed TotalHours, never the estimated ContentDuration.
        Activity a = new Activity("Pluralsight", PLURALSIGHT, row, null,
            Values.email(Values.text(r, "Email")), content, Values.text(r, "ContentName"),
            courses.get(content), Values.isoDate(Values.text(r, "StartDate")), lastView, null, null,
            completed ? lastView : null, completed, null,
            raw == null ? null : raw.multiply(HUNDRED), Values.decimal(Values.text(r, "TotalHours")),
            null, lastView, r.toMap());
        store(run, a, identity);
      }
    }
    return run.finish();
  }

  public ImportRun.Summary importSupplementary(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, SUPPLEMENTARY);
    Set<String> known = new HashSet<>(jdbc.queryForList("SELECT course_id FROM course", String.class));
    try (CsvReader rdr = new CsvReader(dir.resolve(SUPPLEMENTARY), ',')) {
      for (CSVRecord r : (Iterable<CSVRecord>) rdr::iterator) {
        int row = (int) r.getRecordNumber() + 1;
        run.countRow();
        String id = Values.text(r, "ActivityID");
        if (id == null) {
          run.rejectRow();
          run.error("supplementary.missing_id", "Row has no ActivityID", row, null);
          continue;
        }
        String course = Values.text(r, "CourseID");
        if (course != null && !known.contains(course)) {
          run.warn("activity.unknown_course", "The course is not in the catalogue", row,
              Map.of("courseId", course));
        }
        BigDecimal progress = Values.decimal(Values.text(r, "ProgressPercent"));
        LocalDate completion = Values.isoDate(Values.text(r, "CompletionDate"));
        LocalDate date = Values.isoDate(Values.text(r, "ActivityDate"));
        boolean full = progress != null && progress.compareTo(HUNDRED) == 0;
        Activity a = new Activity("Supplementary", SUPPLEMENTARY, row, id,
            Values.email(Values.text(r, "EmployeeEmail")), Values.text(r, "ProviderContentID"),
            null, course, null, null, null, null, completion != null ? completion : full ? date : null,
            completion != null || full, null, progress, Values.decimal(Values.text(r, "Hours")),
            Values.text(r, "RequestID"), date, r.toMap());
        store(run, a, identity);
      }
    }
    return run.finish();
  }

  private IdentityIndex.Match store(ImportRun run, Activity a, IdentityIndex identity) {
    IdentityIndex.Match match = identity.resolve(a.email());
    if (!match.resolved()) {
      run.warn("identity." + match.resolution().name().toLowerCase(),
          "The learner's email identifies no single current person; kept out of indicators",
          a.row(), Map.of("email", String.valueOf(a.email())));
    }
    if (a.courseId() == null) {
      run.info("activity.course_not_in_catalogue", "The provider content has no catalogue course",
          a.row(), Map.of("providerContentId", String.valueOf(a.providerContentId())));
    }
    if (a.completed() && a.completedOn() == null) {
      run.warn("activity.completion_without_date", "Completed, but without any date", a.row(), null);
    }
    if (a.activityDate() == null) {
      run.excludeRow();
      run.warn("activity.no_date", "No activity date: excluded from interval totals", a.row(), null);
    }
    String key = a.source() + ":" + a.file() + "#" + a.row();
    jdbc.update("""
        INSERT INTO learning_activity(source, source_natural_key, person_id, person_email,
          course_id, activity_date, started_at, last_access_at, completed_at, progress_pct, success,
          observed_hours, request_id, payload, source_file, source_row, record_id,
          provider_content_id, content_title, registration_start, registration_end, completed,
          resolution)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT (source_natural_key) DO UPDATE SET person_id = EXCLUDED.person_id,
          person_email = EXCLUDED.person_email, course_id = EXCLUDED.course_id,
          activity_date = EXCLUDED.activity_date, started_at = EXCLUDED.started_at,
          last_access_at = EXCLUDED.last_access_at, completed_at = EXCLUDED.completed_at,
          progress_pct = EXCLUDED.progress_pct, success = EXCLUDED.success,
          observed_hours = EXCLUDED.observed_hours, request_id = EXCLUDED.request_id,
          payload = EXCLUDED.payload, record_id = EXCLUDED.record_id,
          provider_content_id = EXCLUDED.provider_content_id,
          content_title = EXCLUDED.content_title,
          registration_start = EXCLUDED.registration_start,
          registration_end = EXCLUDED.registration_end, completed = EXCLUDED.completed,
          resolution = EXCLUDED.resolution
        """,
        a.source(), key, match.personId(), a.email(), a.courseId(), Values.sql(a.activityDate()),
        Values.startOf(a.start()), Values.startOf(a.lastAccess()), Values.startOf(a.completedOn()),
        a.progress(), a.success(), a.hours(), a.requestId(), write(a.payload()), a.file(), a.row(),
        a.recordId(), a.providerContentId(), a.title() == null ? null : a.title().trim(),
        Values.sql(a.registrationStart()), Values.sql(a.registrationEnd()), a.completed(),
        match.resolution().name());
    if (match.resolved()) run.importRow(); else run.unresolveRow();
    return match;
  }

  /** Provider content identifier → catalogue course, for one provider. */
  private Map<String, String> courses(String provider) {
    Map<String, String> out = new HashMap<>();
    jdbc.query("SELECT provider_content_id, course_id FROM course WHERE provider = ?", rs -> {
      if (rs.getString(1) != null) out.put(rs.getString(1), rs.getString(2));
    }, provider);
    return out;
  }

  private String write(Map<String, String> payload) {
    try {
      return json.writeValueAsString(payload);
    } catch (JsonProcessingException e) {
      return "{}";
    }
  }

  @SafeVarargs
  private static <T> T first(T... values) {
    for (T v : values) if (v != null) return v;
    return null;
  }
}

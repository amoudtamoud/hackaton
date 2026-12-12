package com.learnova.hub.ingestion;

import static org.assertj.core.api.Assertions.assertThat;

import com.learnova.hub.compliance.ComplianceService;
import com.learnova.hub.compliance.ComplianceStatus;
import com.learnova.hub.compliance.Rate;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.kpi.KpiService;
import com.learnova.hub.learningpath.PathProgressService;
import com.learnova.hub.population.MovementApplier;
import com.learnova.hub.snapshot.InitializationService;
import java.io.IOException;
import java.math.BigDecimal;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.apache.commons.csv.CSVRecord;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Order;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.TestMethodOrder;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;

/**
 * Full initialization on an isolated PostgreSQL database, against the real input files.
 *
 * <p>Runs only when IT_DB_URL is set; never point it at a database that matters. Expected values
 * are read from the input files themselves, never written into the test.
 */
@SpringBootTest
@EnabledIfEnvironmentVariable(named = "IT_DB_URL", matches = "jdbc:postgresql:.*")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class IngestionIntegrationTest {
  private static final Path INPUT = Path.of(env("IT_INPUT_DIR", "/data/input"));
  private static Path OUTPUT;
  private static final List<String> TABLES = List.of("person", "email_alias", "person_history",
      "movement_applied", "course", "pifor_group_code", "pifor_course_mapping", "bu_structure",
      "learning_activity", "assignment", "training_request", "approval_decision", "certification",
      "platform_access", "learning_path", "path_module", "path_assignment");

  @DynamicPropertySource
  static void database(DynamicPropertyRegistry registry) throws IOException {
    registry.add("spring.datasource.url", () -> System.getenv("IT_DB_URL"));
    registry.add("spring.datasource.username", () -> env("IT_DB_USER", "it"));
    registry.add("spring.datasource.password", () -> env("IT_DB_PASSWORD", ""));
    registry.add("learnova.data.input-dir", INPUT::toString);
    Path output = Files.createTempDirectory("learnova-it-output");
    OUTPUT = output;
    registry.add("learnova.data.output-dir", output::toString);
  }

  @Autowired InitializationService initialization;
  @Autowired JdbcTemplate jdbc;
  @Autowired ComplianceService compliance;
  @Autowired KpiService kpis;
  @Autowired PathProgressService paths;
  @Autowired ReferenceDateProvider refs;

  private Map<String, ImportRun.Summary> first;
  private Map<String, Long> countsAfterFirst;
  private Map<String, Object> kpisAfterFirst;
  private Map<String, byte[]> directoryAfterFirst = new LinkedHashMap<>();
  private Object ifcamCounts;

  @BeforeAll
  void initializeOnce() throws IOException {
    Map<String, Object> result = initialization.initialize();
    first = summaries(result);
    ifcamCounts = result.get("ifcam.counts") + ", exceptions=" + result.get("ifcam.exceptions");
    for (String f : List.of("IFCAM_Directory.csv", "IFCAM_Change_Report.csv")) {
      directoryAfterFirst.put(f, Files.readAllBytes(OUTPUT.resolve(f)));
    }
    countsAfterFirst = tableCounts();
    kpisAfterFirst = kpis.compute(new KpiService.KpiFilter(null, null, null, null));
    report();
  }

  // --- Source rows ---------------------------------------------------------------------------

  @Test
  @Order(1)
  void everySourceRowIsAccountedFor() throws IOException {
    Map<String, Integer> fileRows = new LinkedHashMap<>();
    for (String file : first.keySet()) fileRows.put(file, rowsOf(file));
    for (ImportRun.Summary s : first.values()) {
      assertThat(s.sourceRows()).as(s.file()).isEqualTo(fileRows.get(s.file()));
      // Every row is stored, or rejected with a diagnostic: nothing disappears silently.
      assertThat(s.imported() + s.rejected()).as(s.file())
          .isEqualTo(s.sourceRows() - excludedBeforeStorage(s));
      if (s.rejected() > 0) assertThat(s.diagnostics()).as(s.file()).isGreaterThan(0);
    }
  }

  @Test
  @Order(2)
  void activityRowsAreAllKeptWithTheirSource() throws IOException {
    for (String file : List.of(ActivityImporter.IFCAM, ActivityImporter.LINKEDIN,
        ActivityImporter.PLURALSIGHT, ActivityImporter.SUPPLEMENTARY)) {
      long stored = count("SELECT COUNT(*) FROM learning_activity WHERE source_file = ?", file);
      assertThat(stored).as(file).isEqualTo(rowsOf(file));
      assertThat(count("SELECT COUNT(*) FROM learning_activity WHERE source_file = ?"
          + " AND (source_row IS NULL OR resolution IS NULL)", file)).isZero();
    }
    // Unidentified people stay in history, without a person.
    assertThat(count("SELECT COUNT(*) FROM learning_activity WHERE resolution <> 'MATCHED'"
        + " AND person_id IS NOT NULL")).isZero();
  }

  // --- Normalization ---------------------------------------------------------------------------

  @Test
  @Order(3)
  void ifcamCompletionHoursAndIdentity() throws IOException {
    int successWithoutDate = 0;
    int blankMinutes = 0;
    Map<Integer, BigDecimal> separated = new HashMap<>();
    Set<String> hrEmails = new HashSet<>(jdbc.queryForList(
        "SELECT email_learnova FROM person UNION SELECT email FROM email_alias", String.class));
    Set<String> unknown = new HashSet<>();
    for (CSVRecord r : records(ActivityImporter.IFCAM, ';')) {
      int row = (int) r.getRecordNumber() + 1;
      String done = Values.text(r, "Date de la première complétude");
      if (done == null) done = Values.text(r, "1ère complétude");
      if ("Yes".equalsIgnoreCase(Values.text(r, "Success")) && done == null) {
        successWithoutDate++;
        assertThat(activity(ActivityImporter.IFCAM, row, "completed")).isEqualTo(Boolean.FALSE);
      }
      String minutes = Values.text(r, "Temps passé (min)");
      if (minutes == null) blankMinutes++;
      else if (minutes.contains(",")) separated.put(row, new BigDecimal(minutes.replace(",", "")));
      String email = Values.email(Values.text(r, "Email address"));
      if (!hrEmails.contains(email)) unknown.add(email);
    }
    assertThat(diagnostics(ActivityImporter.IFCAM, "ifcam.success_without_completion"))
        .isEqualTo(successWithoutDate);
    assertThat(count("SELECT COUNT(*) FROM learning_activity WHERE source_file = ?"
        + " AND observed_hours IS NULL", ActivityImporter.IFCAM)).isEqualTo(blankMinutes);
    for (var e : separated.entrySet()) {
      BigDecimal hours = (BigDecimal) activity(ActivityImporter.IFCAM, e.getKey(), "observed_hours");
      assertThat(hours.multiply(BigDecimal.valueOf(60)).doubleValue())
          .isCloseTo(e.getValue().doubleValue(), org.assertj.core.data.Offset.offset(0.001));
    }
    assertThat(diagnostics(ActivityImporter.IFCAM, "ifcam.minutes_thousands_separator"))
        .isEqualTo(separated.size());
    assertThat(jdbc.queryForList("SELECT DISTINCT person_email FROM learning_activity WHERE"
        + " source_file = ? AND resolution = 'UNMATCHED'", String.class, ActivityImporter.IFCAM))
        .containsExactlyInAnyOrderElementsOf(unknown);
  }

  @Test
  @Order(4)
  void pluralsightUsesObservedHoursAndFullCompletion() throws IOException {
    for (CSVRecord r : records(ActivityImporter.PLURALSIGHT, ',')) {
      int row = (int) r.getRecordNumber() + 1;
      BigDecimal raw = new BigDecimal(r.get("CompletionPercentage"));
      assertThat(activity(ActivityImporter.PLURALSIGHT, row, "completed"))
          .isEqualTo(raw.compareTo(BigDecimal.ONE) == 0);
      BigDecimal hours = (BigDecimal) activity(ActivityImporter.PLURALSIGHT, row, "observed_hours");
      assertThat(hours).isEqualByComparingTo(r.get("TotalHours"));
    }
  }

  // --- Repeated initialization ------------------------------------------------------------------

  @Test
  @Order(5)
  void secondInitializationChangesNothing() throws IOException {
    Map<String, ImportRun.Summary> second = summaries(initialization.initialize());
    assertThat(tableCounts()).isEqualTo(countsAfterFirst);
    for (String file : first.keySet()) {
      ImportRun.Summary a = first.get(file), b = second.get(file);
      assertThat(List.of(b.sourceRows(), b.imported(), b.unresolved(), b.excluded(), b.rejected()))
          .as(file)
          .isEqualTo(List.of(a.sourceRows(), a.imported(), a.unresolved(), a.excluded(), a.rejected()));
    }
    // §5.6: the directory and its change report are byte-identical on a second run.
    for (var e : directoryAfterFirst.entrySet()) {
      byte[] now = Files.readAllBytes(OUTPUT.resolve(e.getKey()));
      if (!java.util.Arrays.equals(now, e.getValue())) {
        List<String> before = new String(e.getValue(), java.nio.charset.StandardCharsets.UTF_8).lines().toList();
        List<String> after = new String(now, java.nio.charset.StandardCharsets.UTF_8).lines().toList();
        int i = 0;
        while (i < Math.min(before.size(), after.size()) && before.get(i).equals(after.get(i))) i++;
        assertThat(i < after.size() ? after.get(i) : "<end>").as(e.getKey() + " line " + (i + 1))
            .isEqualTo(i < before.size() ? before.get(i) : "<end>");
      }
    }
    Map<String, Object> again = kpis.compute(new KpiService.KpiFilter(null, null, null, null));
    assertThat(again.toString()).isEqualTo(kpisAfterFirst.toString());
  }

  // --- Business services ----------------------------------------------------------------------

  @Test
  @Order(6)
  void requestStatesComeFromTheDecisionHistory() throws IOException {
    Map<String, String> given = new HashMap<>();
    for (CSVRecord r : records(WorkflowImporter.REQUESTS, ',')) given.put(r.get("RequestID"), r.get("State"));
    Map<String, String> derived = new HashMap<>();
    jdbc.query("SELECT request_id, state FROM training_request", rs -> {
      derived.put(rs.getString(1), rs.getString(2));
    });
    assertThat(derived).isEqualTo(given);
  }

  @Test
  @Order(7)
  void employeeRateExcludesUnresolvedAndCountsAtRisk() {
    var evals = compliance.evaluateAll();
    Rate rate = compliance.employeeRate(evals);
    long concerned = evals.stream().filter(e -> e.status() != ComplianceStatus.Unresolved
        && e.status() != ComplianceStatus.NotApplicable).count();
    long compliant = evals.stream().filter(e -> e.status() == ComplianceStatus.Compliant
        || e.status() == ComplianceStatus.AtRisk).count();
    assertThat(rate.denominator()).isEqualTo(concerned);
    assertThat(rate.numerator()).isEqualTo(compliant);
    // People without a supported primary BU are Unresolved, or Non-Compliant first.
    for (var e : evals) {
      if ("Unknown".equals(e.bu())) {
        assertThat(e.status()).isIn(ComplianceStatus.Unresolved, ComplianceStatus.NonCompliant);
      }
    }
    // Obligations only come from PIFOR and mandatory assignments, never recommendations.
    Set<String> recommended = new HashSet<>(jdbc.queryForList("""
        SELECT a.person_id || '|' || a.course_id FROM assignment a WHERE a.mandatory = FALSE
        EXCEPT SELECT a.person_id || '|' || a.course_id FROM assignment a WHERE a.mandatory = TRUE
        """, String.class));
    Set<String> piforCourses = new HashSet<>(
        jdbc.queryForList("SELECT course_id FROM pifor_course_mapping", String.class));
    for (var e : evals) {
      for (var o : e.obligations()) {
        if (!piforCourses.contains(o.courseId())) {
          assertThat(recommended).doesNotContain(e.personId() + "|" + o.courseId());
        }
      }
    }
  }

  @Test
  @Order(8)
  @SuppressWarnings("unchecked")
  void kpisUseApprovedRequestsFiltersAndActivityStatuses() {
    Map<String, Object> all = kpisAfterFirst;
    Rate implementation = (Rate) all.get("implementationRate");
    long approved = count("""
        SELECT COUNT(*) FROM training_request WHERE state = 'Approved'
          AND created_at >= ? AND created_at < ?
        """, java.sql.Date.valueOf(refs.reportingIntervalStart()),
        java.sql.Date.valueOf(refs.reportingIntervalEnd().plusDays(1)));
    assertThat(implementation.denominator()).isEqualTo(approved);
    Map<String, Long> statuses = (Map<String, Long>) all.get("trainingStatus");
    assertThat(statuses.keySet()).containsExactly("Completed", "NotCompleted", "InProgress", "NotStarted");
    Map<String, Object> hours = (Map<String, Object>) all.get("totalTrainingHours");
    long missing = (Long) hours.get("missing_hours_records");
    assertThat(statuses.values().stream().mapToLong(Long::longValue).sum()).isGreaterThanOrEqualTo(missing);

    // Business units add up to the company, and a filter narrows the population.
    Map<String, Object> byBu = (Map<String, Object>) all.get("complianceByBu");
    long numerator = 0, denominator = 0;
    for (Object v : byBu.values()) {
      Rate r = (Rate) ((Map<String, Object>) v).get("employeeRate");
      numerator += r.numerator();
      denominator += r.denominator();
    }
    Rate company = (Rate) ((Map<String, Object>) all.get("complianceRate")).get("employeeRate");
    assertThat(List.of(numerator, denominator)).containsExactly(company.numerator(), company.denominator());
    String someBu = byBu.keySet().stream().filter(b -> !"Unknown".equals(b)).findFirst().orElseThrow();
    Map<String, Object> filtered = kpis.compute(new KpiService.KpiFilter(someBu, null, null, null));
    assertThat((Integer) filtered.get("activeEmployees")).isLessThan((Integer) all.get("activeEmployees"));
    Rate buRate = (Rate) ((Map<String, Object>) filtered.get("complianceRate")).get("employeeRate");
    Rate inCompany = (Rate) ((Map<String, Object>) byBu.get(someBu)).get("employeeRate");
    assertThat(List.of(buRate.numerator(), buRate.denominator()))
        .containsExactly(inCompany.numerator(), inCompany.denominator());
  }

  @Test
  @Order(9)
  void learningPathsUseTheReferenceDate() {
    List<Map<String, Object>> assigned = jdbc.queryForList(
        "SELECT path_id, employee_email FROM path_assignment WHERE resolution = 'MATCHED'");
    assertThat(assigned).isNotEmpty();
    for (var a : assigned) {
      var result = paths.evaluate((String) a.get("path_id"), (String) a.get("employee_email"));
      assertThat(result.errorCode()).isNull();
      assertThat(result.evidenceSources()).hasSize(result.completed());
      assertThat(result.progressPct()).isEqualTo(100.0 * result.completed() / result.totalMandatory());
    }
  }

  @Test
  @Order(10)
  void movementsAreAppliedOnce() throws IOException {
    long effective = 0;
    for (CSVRecord r : records(MovementApplier.FILE, ',')) {
      if (!LocalDate.parse(r.get("EffectiveDate")).isAfter(refs.referenceDate())) effective++;
    }
    assertThat(count("SELECT COUNT(*) FROM movement_applied")).isEqualTo(effective);
    // A joiner is created once, and keeps the values of its movement.
    for (CSVRecord r : records(MovementApplier.FILE, ',')) {
      if ("New Joiner".equals(r.get("Scenario"))) {
        String email = new com.fasterxml.jackson.databind.ObjectMapper().readTree(r.get("AfterJSON"))
            .path("Email K Lx").asText().toLowerCase();
        assertThat(count("SELECT COUNT(*) FROM person WHERE email_learnova = ?", email)).isEqualTo(1);
      }
    }
  }

  // --- Helpers -------------------------------------------------------------------------------

  @SuppressWarnings("unchecked")
  private static Map<String, ImportRun.Summary> summaries(Map<String, Object> result) {
    Map<String, ImportRun.Summary> out = new LinkedHashMap<>();
    for (ImportRun.Summary s : (List<ImportRun.Summary>) result.get("imports")) out.put(s.file(), s);
    return out;
  }

  /** Movements after the reference date are counted but not stored, by design. */
  private static int excludedBeforeStorage(ImportRun.Summary s) {
    return MovementApplier.FILE.equals(s.file()) ? s.excluded() : 0;
  }

  private Map<String, Long> tableCounts() {
    Map<String, Long> out = new LinkedHashMap<>();
    for (String table : TABLES) out.put(table, count("SELECT COUNT(*) FROM " + table));
    return out;
  }

  private long count(String sql, Object... args) {
    Long n = jdbc.queryForObject(sql, Long.class, args);
    return n == null ? 0 : n;
  }

  private long diagnostics(String file, String code) {
    return count("SELECT COUNT(*) FROM diagnostic WHERE file_name = ? AND code = ? AND import_run_id ="
        + " (SELECT MAX(id) FROM import_run WHERE file_name = ?)", file, code, file);
  }

  private Object activity(String file, int row, String column) {
    return jdbc.queryForObject("SELECT " + column + " FROM learning_activity WHERE source_file = ?"
        + " AND source_row = ?", Object.class, file, row);
  }

  private static int rowsOf(String file) throws IOException {
    if (file.endsWith(".xlsx")) {
      try (XlsxReader x = new XlsxReader(INPUT.resolve(file))) {
        var sheet = x.sheet(0);
        int rows = 0;
        for (int r = 1; r <= sheet.getLastRowNum(); r++) if (!x.isBlank(sheet.getRow(r))) rows++;
        return rows;
      }
    }
    return records(file, file.startsWith("20261118") ? ';' : ',').size();
  }

  private static List<CSVRecord> records(String file, char delimiter) throws IOException {
    try (CsvReader rdr = new CsvReader(INPUT.resolve(file), delimiter)) {
      List<CSVRecord> out = new ArrayList<>();
      rdr.iterator().forEachRemaining(out::add);
      return out;
    }
  }

  private static String env(String name, String fallback) {
    String v = System.getenv(name);
    return v == null || v.isBlank() ? fallback : v;
  }

  /** Printed for the run log: actual counts and examples, never asserted as constants. */
  @SuppressWarnings("unchecked")
  private void report() {
    System.out.println("IT-REPORT imports:");
    first.values().forEach(s -> System.out.println("IT-REPORT  " + s));
    System.out.println("IT-REPORT tables: " + countsAfterFirst);
    System.out.println("IT-REPORT unresolved activity emails: " + jdbc.queryForList("""
        SELECT source || ' ' || resolution || ' ' || COUNT(*) || ' rows, ' ||
          COUNT(DISTINCT person_email) || ' emails' FROM learning_activity
        WHERE resolution <> 'MATCHED' GROUP BY source, resolution
        """, String.class));
    System.out.println("IT-REPORT diagnostics: " + jdbc.queryForList("""
        SELECT d.file_name || ' ' || d.code || ' ' || COUNT(*) FROM diagnostic d
        WHERE d.import_run_id IN (SELECT MAX(id) FROM import_run GROUP BY file_name)
        GROUP BY d.file_name, d.code ORDER BY 1
        """, String.class));
    System.out.println("IT-REPORT ifcam: " + ifcamCounts);
    var evals = compliance.evaluateAll();
    // The demo manager's active direct reports, as ScopeService resolves them.
    Set<Long> team = new HashSet<>(jdbc.queryForList("""
        SELECT r.id FROM person m JOIN person r ON r.manager_email = m.email_learnova AND r.is_active
        WHERE m.email_learnova = 'adriana.ramos.01875@example.invalid'
        """, Long.class));
    var teamEvals = evals.stream().filter(e -> team.contains(e.personId())).toList();
    System.out.println("IT-REPORT demo manager team: " + team.size() + " active reports, "
        + teamEvals.size() + " active on the reference date, employee rate "
        + brief(compliance.employeeRate(teamEvals)));
    Map<ComplianceStatus, Long> statuses = new java.util.TreeMap<>();
    evals.forEach(e -> statuses.merge(e.status(), 1L, Long::sum));
    System.out.println("IT-REPORT active evaluated: " + evals.size() + " " + statuses);
    for (String key : List.of("activeEmployees", "complianceRate", "trainingRequests",
        "implementationRate", "trainingStatus", "obligationStatus", "totalTrainingHours",
        "averageTrainingHours", "distinctCourses", "individualParticipations", "coverage")) {
      System.out.println("IT-REPORT kpi " + key + ": " + brief(kpisAfterFirst.get(key)));
    }
    Map<String, Object> byBu = (Map<String, Object>) kpisAfterFirst.get("complianceByBu");
    byBu.forEach((bu, v) -> System.out.println("IT-REPORT bu " + bu + ": " + brief(v)));
    jdbc.queryForList("SELECT DISTINCT path_id, employee_email FROM path_assignment"
        + " WHERE resolution = 'MATCHED' ORDER BY 1, 2 LIMIT 3").forEach(a ->
        System.out.println("IT-REPORT path " + paths.evaluate((String) a.get("path_id"),
            (String) a.get("employee_email"))));
  }

  /** Rates without their long list of contributing identifiers. */
  private static String brief(Object value) {
    return String.valueOf(value).replaceAll("contributingIds=\\[[^\\]]*\\]", "ids=…");
  }
}

package com.learnova.hub.agent;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.compliance.ComplianceService;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.ingestion.CsvReader;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.JwtService;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.Session;
import com.learnova.hub.snapshot.InitializationService;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import org.apache.commons.csv.CSVRecord;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.web.servlet.MockMvc;

/**
 * The AI agent API on the real datasets, called with signed demo sessions. Runs only with an
 * isolated database (IT_DB_URL). Expected values come from the files and the business services.
 */
@SpringBootTest
@AutoConfigureMockMvc
@EnabledIfEnvironmentVariable(named = "IT_DB_URL", matches = "jdbc:postgresql:.*")
@TestInstance(TestInstance.Lifecycle.PER_CLASS)
class AgentApiIntegrationTest {
  private static final Path INPUT = Path.of(env("IT_INPUT_DIR", "/data/input"));
  private static Path output;
  // Demo identities of the project README.
  private static final String MANAGER = "adriana.ramos.01875@example.invalid";
  private static final String EMPLOYEE = "adriana.esteves.00279@example.invalid";
  private static final String TRAINING = "pedro.almeida.luar.00030@example.invalid";

  @DynamicPropertySource
  static void database(DynamicPropertyRegistry registry) throws IOException {
    registry.add("spring.datasource.url", () -> System.getenv("IT_DB_URL"));
    registry.add("spring.datasource.username", () -> env("IT_DB_USER", "it"));
    registry.add("spring.datasource.password", () -> env("IT_DB_PASSWORD", ""));
    registry.add("learnova.data.input-dir", INPUT::toString);
    output = Files.createTempDirectory("learnova-agent-it");
    registry.add("learnova.data.output-dir", output::toString);
  }

  @Autowired MockMvc mvc;
  @Autowired JwtService jwt;
  @Autowired InitializationService initialization;
  @Autowired ComplianceService compliance;
  @Autowired PersonRepository persons;
  @Autowired ReferenceDateProvider refs;
  @Autowired JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();

  @BeforeAll
  void initialize() throws IOException {
    initialization.initialize();
  }

  private String token(String email, Role role) {
    return "Bearer " + jwt.issue(new Session(email, role, "demo"));
  }

  private JsonNode call(String path, String email, Role role, int expected) throws Exception {
    var result = mvc.perform(get(path).header("Authorization", token(email, role)))
        .andExpect(status().is(expected)).andReturn();
    String body = result.getResponse().getContentAsString(StandardCharsets.UTF_8);
    return body.isBlank() ? null : json.readTree(body);
  }

  private String ref() {
    return refs.referenceDate().toString();
  }

  @Test
  void contextComesFromTheSignedSession() throws Exception {
    JsonNode context = call("/api/agent/context", MANAGER, Role.Manager, 200);
    assertThat(context.get("role").asText()).isEqualTo("Manager");
    assertThat(context.get("userId").asText())
        .isEqualTo(persons.findByEmail(MANAGER).orElseThrow().learnovaCode());
    assertThat(context.get("referenceDate").asText()).isEqualTo(ref());
    mvc.perform(get("/api/agent/context")).andExpect(status().is4xxClientError());
    // Endpoints of the other specialists do not exist yet: missing, not forbidden.
    call("/api/agent/simulation/scenarios?scope=PERSONAL", EMPLOYEE, Role.Employee, 404);
  }

  @Test
  void managerSeesActiveDirectReportsOnly() throws Exception {
    PersonRow manager = persons.findByEmail(MANAGER).orElseThrow();
    Set<Long> reports = new HashSet<>();
    for (PersonRow p : persons.activeReportsOf(manager.emailLearnova())) {
      if (p.isActiveOn(refs.referenceDate())) reports.add(p.id());
    }
    JsonNode status = call("/api/agent/compliance/status?scope=DIRECT_REPORTS&referenceDate=" + ref(),
        MANAGER, Role.Manager, 200);
    assertThat(status.get("activeHeadcount").asInt()).isEqualTo(reports.size());
    JsonNode items = call("/api/agent/compliance/obligations?scope=DIRECT_REPORTS", MANAGER, Role.Manager, 200);
    Set<String> codes = new HashSet<>();
    items.get("items").forEach(i -> codes.add(i.get("employeeId").asText()));
    Set<String> allowed = new HashSet<>();
    persons.activeReportsOf(manager.emailLearnova()).forEach(p -> allowed.add(p.learnovaCode()));
    assertThat(allowed).containsAll(codes);

    // The dashboard returns the same people and the same rate.
    JsonNode team = call("/api/compliance/team", MANAGER, Role.Manager, 200);
    assertThat(team.get("items").size()).isEqualTo(reports.size());
    JsonNode rate = team.get("summary").get("employeeRate");
    assertThat(rate.get("numerator").asLong()).isEqualTo(status.get("numerator").asLong());
    assertThat(rate.get("denominator").asLong()).isEqualTo(status.get("denominator").asLong());
  }

  @Test
  void scopesAndEmployeesOutsideThemAreRefused() throws Exception {
    PersonRow manager = persons.findByEmail(MANAGER).orElseThrow();
    Set<String> team = new HashSet<>();
    persons.activeReportsOf(manager.emailLearnova()).forEach(p -> team.add(p.learnovaCode()));
    String outsider = persons.active().stream().map(PersonRow::learnovaCode)
        .filter(code -> !team.contains(code) && !code.equals(manager.learnovaCode()))
        .findFirst().orElseThrow();
    call("/api/agent/compliance/status?scope=DIRECT_REPORTS&employeeId=" + outsider, MANAGER, Role.Manager, 403);
    call("/api/agent/compliance/status?scope=DIRECT_REPORTS&employeeId=UNKNOWN-1", MANAGER, Role.Manager, 403);
    call("/api/agent/compliance/status?scope=COMPANY", MANAGER, Role.Manager, 403);
    call("/api/agent/compliance/status?scope=DIRECT_REPORTS", EMPLOYEE, Role.Employee, 403);
    call("/api/agent/compliance/status?scope=PERSONAL", TRAINING, Role.Finance, 403);
    call("/api/agent/compliance/status?scope=PERSONAL&referenceDate=2020-01-01", EMPLOYEE, Role.Employee, 422);
    JsonNode mine = call("/api/agent/compliance/obligations?scope=PERSONAL", EMPLOYEE, Role.Employee, 200);
    String own = persons.findByEmail(EMPLOYEE).orElseThrow().learnovaCode();
    mine.get("items").forEach(i -> assertThat(i.get("employeeId").asText()).isEqualTo(own));
  }

  @Test
  void companyFiguresMatchTheComplianceService() throws Exception {
    var all = compliance.evaluateAll();
    var rate = compliance.employeeRate(all);
    JsonNode status = call("/api/agent/compliance/status?scope=COMPANY&referenceDate=" + ref(),
        TRAINING, Role.Training, 200);
    assertThat(status.get("activeHeadcount").asInt()).isEqualTo(all.size());
    assertThat(status.get("numerator").asLong()).isEqualTo(rate.numerator());
    assertThat(status.get("denominator").asLong()).isEqualTo(rate.denominator());
    assertThat(status.get("complianceRate").asDouble())
        .isEqualTo(100.0 * rate.numerator() / rate.denominator());
    long counted = 0;
    for (String k : List.of("compliant", "atRisk", "nonCompliant", "unresolved", "notApplicable")) {
      counted += status.get(k).asLong();
    }
    assertThat(counted).isEqualTo(status.get("activeHeadcount").asLong());
    assertThat(status.get("source").get("type").asText()).isEqualTo("CALCULATION");

    JsonNode metrics = call("/api/agent/analytics/compliance-metrics?scope=COMPANY&referenceDate=" + ref()
        + "&startDate=2026-01-01&endDate=" + ref(), TRAINING, Role.Training, 200);
    JsonNode employeeRate = metrics.get("metrics").get(0);
    assertThat(employeeRate.get("metric").asText()).isEqualTo("EMPLOYEE_COMPLIANCE_RATE");
    assertThat(employeeRate.get("numerator").asLong()).isEqualTo(rate.numerator());
  }

  @Test
  void everyItemCitesItsSourceRecord() throws Exception {
    JsonNode items = call("/api/agent/compliance/obligations?scope=COMPANY", TRAINING, Role.Training, 200);
    assertThat(items.get("items").size()).isPositive();
    Set<String> ids = new HashSet<>();
    Set<String> references = new HashSet<>();
    for (JsonNode i : items.get("items")) {
      JsonNode source = i.get("source");
      assertThat(source.get("file").asText()).isNotBlank();
      assertThat(source.get("recordId").asText()).isNotBlank();
      assertThat(ids.add(i.get("obligationId").asText())).isTrue();
      if ("PIFOR_MAPPING".equals(source.get("type").asText())) {
        // A mapping row is shared by everyone it applies to: the reference names the person.
        assertThat(source.get("row").isNull()).isTrue();
        assertThat(source.get("recordId").asText()).startsWith(i.get("employeeId").asText() + ":");
      } else if (!"assignment".equals(source.get("file").asText())) {
        assertThat(source.get("row").asInt()).isGreaterThan(1);
      }
      // Two obligations never cite the same record, or they would look like one.
      String reference = source.get("row").isNull()
          ? source.get("file").asText() + ":" + source.get("recordId").asText()
          : source.get("file").asText() + "#" + source.get("row").asInt();
      assertThat(references.add(reference)).as(reference).isTrue();
    }
  }

  @Test
  void validatedRelevantCertificationsAreObligations() throws IOException {
    LocalDate ref = refs.referenceDate();
    Set<Long> active = new HashSet<>();
    compliance.evaluateAll().forEach(e -> active.add(e.personId()));
    Set<String> expected = new HashSet<>();
    for (CSVRecord r : records("Certifications.csv")) {
      boolean validated = "Validated".equals(r.get("ValidationState"));
      boolean relevant = "True".equalsIgnoreCase(r.get("RoleRelevant"));
      String obtained = r.get("ObtainedDate");
      boolean obtainedByRef = obtained.isBlank() || !LocalDate.parse(obtained).isAfter(ref);
      Long person = persons.findByEmail(r.get("EmployeeEmail")).map(PersonRow::id).orElse(null);
      if (validated && relevant && obtainedByRef && person != null && active.contains(person)) {
        expected.add(r.get("CertificationID"));
      }
    }
    Set<String> actual = new HashSet<>();
    compliance.evaluateAll().forEach(e -> e.obligations().stream()
        .filter(ComplianceService.EvaluatedObligation::isCertification)
        .forEach(o -> actual.add(o.courseId())));
    // No certification in the file replaces another, so every counted one is an obligation.
    assertThat(actual).isEqualTo(expected);
    // Certifications never enter training-level rates.
    var all = compliance.evaluateAll();
    for (String id : expected) assertThat(compliance.trainingRate(id, all).denominator()).isZero();
  }

  @Test
  void readsDoNotWriteObligationStates() throws Exception {
    Long before = jdbc.queryForObject("SELECT COUNT(*) FROM obligation_state", Long.class);
    String last = jdbc.queryForObject("SELECT COALESCE(MAX(updated_at)::text, '') FROM obligation_state", String.class);
    call("/api/agent/compliance/status?scope=COMPANY", TRAINING, Role.Training, 200);
    call("/api/compliance/team", MANAGER, Role.Manager, 200);
    assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM obligation_state", Long.class)).isEqualTo(before);
    assertThat(jdbc.queryForObject("SELECT COALESCE(MAX(updated_at)::text, '') FROM obligation_state", String.class))
        .isEqualTo(last);
  }

  @Test
  void internalizationKeepsItsExternalId() throws IOException {
    String directory = Files.readString(output.resolve("IFCAM_Directory.csv"), StandardCharsets.UTF_8);
    for (CSVRecord r : records("Employee_Movements.csv")) {
      if (!"Internalization".equals(r.get("Scenario"))) continue;
      String externalId = r.get("EmployeeExternalIDBefore");
      var after = json.readTree(r.get("AfterJSON"));
      String newEmail = after.path("Email K Lx").asText().toLowerCase();
      String newCode = after.path("Internal KLx").asText();
      List<String> rows = new ArrayList<>(directory.lines().filter(l -> l.startsWith(externalId + ";")).toList());
      assertThat(rows).as(externalId).hasSize(1);
      assertThat(rows.get(0)).contains(newEmail).contains(newCode);
      assertThat(directory).doesNotContain("NEW-" + newCode);
    }
  }


  // --- Step 10.4: analytics ------------------------------------------------------------------

  private String interval() {
    return "&referenceDate=" + ref() + "&startDate=" + refs.reportingIntervalStart()
        + "&endDate=" + refs.reportingIntervalEnd();
  }

  private static JsonNode metric(JsonNode response, String name) {
    for (JsonNode m : response.get("metrics")) if (m.get("metric").asText().equals(name)) return m;
    throw new AssertionError("missing metric " + name);
  }

  @Test
  void analyticsAgreeWithTheDashboard() throws Exception {
    JsonNode dashboard = call("/api/kpis", TRAINING, Role.Training, 200);
    JsonNode agent = call("/api/agent/analytics/kpi-overview?scope=COMPANY" + interval(),
        TRAINING, Role.Training, 200);
    JsonNode rate = metric(agent, "IMPLEMENTATION_RATE");
    assertThat(rate.get("numerator").asLong())
        .isEqualTo(dashboard.get("implementationRate").get("numerator").asLong());
    assertThat(rate.get("denominator").asLong())
        .isEqualTo(dashboard.get("approvedRequests").asLong());
    assertThat(metric(agent, "INDIVIDUAL_PARTICIPATIONS").get("value").asLong())
        .isEqualTo(dashboard.get("individualParticipations").asLong());
    long statuses = 0;
    for (String s : List.of("STATUS_COMPLETED", "STATUS_NOT_COMPLETED", "STATUS_IN_PROGRESS", "STATUS_NOT_STARTED")) {
      statuses += metric(agent, s).get("value").asLong();
    }
    assertThat(statuses).isEqualTo(dashboard.get("individualParticipations").asLong());
    assertThat(metric(agent, "TOTAL_TRAINING_HOURS").get("value").asDouble())
        .isEqualTo(dashboard.get("totalTrainingHours").get("value").asDouble());
    assertThat(metric(agent, "RECORDS_MISSING_HOURS").get("value").asLong())
        .isEqualTo(dashboard.get("totalTrainingHours").get("missing_hours_records").asLong());
    assertThat(metric(agent, "ACTIVE_EMPLOYEES").get("value").asLong())
        .isEqualTo(dashboard.get("activeEmployees").asLong());
    assertThat(agent.get("coverage").get("providers").size()).isPositive();
    assertThat(agent.get("evidence").size()).isEqualTo(4);

    // A manager's dashboard and agent figures cover the same direct reports.
    JsonNode team = call("/api/kpis", MANAGER, Role.Manager, 200);
    JsonNode teamAgent = call("/api/agent/analytics/kpi-overview?scope=DIRECT_REPORTS" + interval(),
        MANAGER, Role.Manager, 200);
    assertThat(team.get("activeEmployees").asLong())
        .isEqualTo(metric(teamAgent, "ACTIVE_EMPLOYEES").get("value").asLong())
        .isLessThan(dashboard.get("activeEmployees").asLong());
  }

  @Test
  void businessUnitsAddUpAndFiltersNarrow() throws Exception {
    JsonNode byBu = call("/api/agent/analytics/compliance-by-business-unit?scope=COMPANY" + interval(),
        TRAINING, Role.Training, 200);
    long head = 0, num = 0, den = 0;
    for (JsonNode row : byBu.get("businessUnits")) {
      head += row.get("activeHeadcount").asLong();
      num += row.get("compliance").get("numerator").asLong();
      den += row.get("compliance").get("denominator").asLong();
    }
    assertThat(List.of(head, num, den)).containsExactly(byBu.get("activeHeadcount").asLong(),
        byBu.get("total").get("numerator").asLong(), byBu.get("total").get("denominator").asLong());
    String bu = byBu.get("businessUnits").get(0).get("businessUnit").asText();
    JsonNode one = call("/api/agent/analytics/training-hours?scope=COMPANY" + interval()
        + "&businessUnit=" + bu.replace(" ", "%20"), TRAINING, Role.Training, 200);
    assertThat(one.get("query").get("businessUnit").asText()).isEqualTo(bu);
    assertThat(metric(one, "ACTIVE_EMPLOYEES").get("value").asLong())
        .isEqualTo(byBu.get("businessUnits").get(0).get("activeHeadcount").asLong());
    call("/api/agent/analytics/kpi-overview?scope=COMPANY" + interval(), MANAGER, Role.Manager, 403);
  }

  // --- Step 10.5: learning -------------------------------------------------------------------

  @Test
  void learningContextBelongsToOneAuthorizedEmployee() throws Exception {
    String own = persons.findByEmail(EMPLOYEE).orElseThrow().learnovaCode();
    JsonNode context = call("/api/agent/learning/recommendation-context?scope=PERSONAL",
        EMPLOYEE, Role.Employee, 200);
    assertThat(context.get("employeeId").isNull()).isTrue();
    assertThat(context.get("profile").get("employeeId").asText()).isEqualTo(own);
    for (String section : List.of("records", "assignments", "paths", "certifications", "access")) {
      context.get(section).forEach(r -> assertThat(r.get("employeeId").asText()).isEqualTo(own));
    }
    assertThat(context.get("courses").size()).isPositive();
    for (JsonNode access : context.get("access")) {
      // An entitlement is known only with its source record.
      assertThat(access.get("status").asText().equals("UNKNOWN") || access.hasNonNull("source")).isTrue();
    }
    call("/api/agent/learning/profile?scope=DIRECT_REPORTS", MANAGER, Role.Manager, 400);
    PersonRow manager = persons.findByEmail(MANAGER).orElseThrow();
    String report = persons.activeReportsOf(manager.emailLearnova()).get(0).learnovaCode();
    call("/api/agent/learning/paths?scope=DIRECT_REPORTS&employeeId=" + report, MANAGER, Role.Manager, 200);
    call("/api/agent/learning/paths?scope=DIRECT_REPORTS&employeeId=" + own, MANAGER, Role.Manager,
        persons.activeReportsOf(manager.emailLearnova()).stream().anyMatch(p -> p.learnovaCode().equals(own)) ? 200 : 403);
  }

  // --- Step 10.6: data quality ---------------------------------------------------------------

  @Test
  void dataQualityIsReadOnlyAndForTrainingOnly() throws Exception {
    call("/api/agent/data-quality/overview?scope=DIRECT_REPORTS", MANAGER, Role.Manager, 403);
    Long runs = jdbc.queryForObject("SELECT COUNT(*) FROM import_run", Long.class);
    JsonNode overview = call("/api/agent/data-quality/overview?scope=COMPANY&referenceDate=" + ref(),
        TRAINING, Role.Training, 200);
    assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM import_run", Long.class)).isEqualTo(runs);
    JsonNode sync = overview.get("synchronization");
    long added = 0, removed = 0, modified = 0;
    for (JsonNode c : overview.get("changes")) {
      switch (c.get("changeType").asText()) {
        case "ADDED" -> added++;
        case "REMOVED" -> removed++;
        default -> modified++;
      }
    }
    assertThat(List.of(added, removed, modified)).containsExactly(sync.get("added").asLong(),
        sync.get("removed").asLong(), sync.get("modified").asLong());
    assertThat(overview.get("movements").size()).isEqualTo(records("Employee_Movements.csv").size());
    String text = overview.toString();
    assertThat(text).doesNotContain("@example.invalid");
  }

  @Test
  void internalizationEvidenceShowsPreservedIdentityAndHistory() throws Exception {
    for (CSVRecord r : records("Employee_Movements.csv")) {
      if (!"Internalization".equals(r.get("Scenario"))) continue;
      String id = r.get("MovementID");
      JsonNode evidence = call("/api/agent/data-quality/change-evidence?scope=COMPANY&movementId=" + id,
          TRAINING, Role.Training, 200);
      JsonNode movement = evidence.get("movement");
      assertThat(movement.get("externalIdAfter").asText()).isEqualTo(r.get("EmployeeExternalIDBefore"));
      assertThat(evidence.get("change").get("movementId").asText()).isEqualTo(id);
      JsonNode continuity = evidence.get("continuity");
      assertThat(continuity.get("historyRecordsLinked").asLong())
          .isEqualTo(continuity.get("historyRecordsBefore").asLong());
    }
  }

  @Test
  void changeReportValuesAreTheFinalDirectoryValues() throws IOException {
    var directory = new java.util.HashMap<String, java.util.Map<String, String>>();
    try (CsvReader rdr = new CsvReader(output.resolve("IFCAM_Directory.csv"), ';')) {
      rdr.iterator().forEachRemaining(r -> directory.put(r.get("ExternalId"), r.toMap()));
    }
    try (CsvReader rdr = new CsvReader(output.resolve("IFCAM_Change_Report.csv"), ',')) {
      rdr.iterator().forEachRemaining(r -> {
        if (!"Modified".equals(r.get("Action"))) return;
        assertThat(directory.get(r.get("ExternalId")).get(r.get("Field")))
            .as(r.get("ExternalId") + " " + r.get("Field")).isEqualTo(r.get("After"));
      });
    }
  }

  private static List<CSVRecord> records(String file) throws IOException {
    try (CsvReader rdr = new CsvReader(INPUT.resolve(file), ',')) {
      List<CSVRecord> out = new ArrayList<>();
      rdr.iterator().forEachRemaining(out::add);
      return out;
    }
  }

  private static String env(String name, String fallback) {
    String v = System.getenv(name);
    return v == null || v.isBlank() ? fallback : v;
  }
}

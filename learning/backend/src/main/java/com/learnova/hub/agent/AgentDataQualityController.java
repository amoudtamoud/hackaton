package com.learnova.hub.agent;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.learnova.hub.agent.AgentContract.Source;
import com.learnova.hub.compliance.BuDirectory;
import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.ingestion.CsvReader;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.TreeMap;
import org.apache.commons.csv.CSVRecord;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Data quality evidence for the Data Quality agent (Training only). Read-only: it reads the
 * directory and change report written by the last initialization, the import diagnostics,
 * movements and identity resolutions. Nothing is recomputed or written, and every item cites
 * the record it comes from. Names and emails are never returned.
 */
@RestController
@RequestMapping("/api/agent/data-quality")
public class AgentDataQualityController {
  static final String CHANGE_REPORT = "IFCAM_Change_Report.csv";
  static final String DIRECTORY = "IFCAM_Directory.csv";
  static final String PREVIOUS = "generic_KLx_AC_PIFOR_20261106.csv";
  static final String MOVEMENTS = "Employee_Movements.csv";
  static final String PRM_FALLBACK = "I9000035";
  private static final int MAX_SOURCES = 20;
  private static final Set<String> PERSONAL_FIELDS =
      Set.of("Mail", "Login", "LastName", "FirstName", "BornOn", "Gender", "Prefix");
  private static final Map<String, String> MOVEMENT_TYPES = Map.of(
      "New Joiner", "NEW_JOINER", "Departure", "DEPARTURE", "Internalization", "INTERNALIZATION",
      "Manager Change", "MANAGER_CHANGE", "BU Change", "BUSINESS_UNIT_CHANGE",
      "Employee Data Change", "EMPLOYEE_DATA_CHANGE", "Internal Mobility", "INTERNAL_MOBILITY",
      "PIFOR Recalculation", "PIFOR_RECALCULATION", "Unchanged", "UNCHANGED");

  private final AgentComplianceController compliance;
  private final ScopeService scope;
  private final PersonRepository persons;
  private final ReferenceDateProvider refs;
  private final JdbcTemplate jdbc;
  private final ObjectMapper json = new ObjectMapper();

  @Value("${learnova.data.input-dir}") private String inputDir;
  @Value("${learnova.data.output-dir}") private String outputDir;

  public AgentDataQualityController(AgentComplianceController compliance, ScopeService scope,
                                    PersonRepository persons, ReferenceDateProvider refs,
                                    JdbcTemplate jdbc) {
    this.compliance = compliance; this.scope = scope; this.persons = persons; this.refs = refs;
    this.jdbc = jdbc;
  }

  // --- Request and data snapshot -----------------------------------------------------------

  /** The query, echoed unchanged, and the person it is narrowed to, if any. */
  private record Request(Map<String, Object> query, Long personId) {}

  private Request request(String scopeName, String referenceDate, String employeeId,
                          String movementId, String externalId) {
    scope.requireRole(Role.Training);
    var scoped = compliance.authorize(scopeName, referenceDate, employeeId);
    Long person = scoped.employeeId() == null ? null : scoped.people().iterator().next();
    Map<String, Object> query = new LinkedHashMap<>();
    query.put("scope", scoped.scope());
    query.put("referenceDate", scoped.referenceDate());
    query.put("employeeId", scoped.employeeId());
    query.put("movementId", blank(movementId));
    query.put("externalId", blank(externalId));
    return new Request(query, person);
  }

  /** Rows of a file by ExternalId, with their row number (header = 1). */
  private record Rows(Map<String, Integer> rowOf, Map<String, Map<String, String>> values) {}

  private Rows rows(Path file, char delimiter, String idColumn) {
    Map<String, Integer> rowOf = new LinkedHashMap<>();
    Map<String, Map<String, String>> values = new HashMap<>();
    if (!Files.exists(file)) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "the directory was not synchronized yet");
    }
    try (CsvReader rdr = new CsvReader(file, delimiter)) {
      for (Iterator<CSVRecord> it = rdr.iterator(); it.hasNext(); ) {
        CSVRecord r = it.next();
        String id = r.isMapped(idColumn) ? r.get(idColumn).trim() : "";
        if (id.isEmpty()) continue;
        rowOf.put(id, (int) r.getRecordNumber() + 1);
        values.put(id, r.toMap());
      }
    } catch (IOException e) {
      throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "a directory file cannot be read");
    }
    return new Rows(rowOf, values);
  }

  /** Everything the endpoints read, once per request. */
  private final class Snapshot {
    final Rows previous = rows(Path.of(inputDir, PREVIOUS), ';', "ExternalID");
    final Rows directory = rows(Path.of(outputDir, DIRECTORY), ';', "ExternalId");
    final Map<Long, PersonRow> people = new HashMap<>();
    final Map<String, PersonRow> byEmail = new HashMap<>();
    final Map<Long, String> directoryIdOf = new HashMap<>();
    final List<Map<String, Object>> movements;
    final List<Map<String, Object>> changes;

    Snapshot() {
      for (PersonRow p : persons.findAll()) {
        people.put(p.id(), p);
        byEmail.put(p.emailLearnova().toLowerCase(), p);
      }
      jdbc.query("SELECT person_id, email FROM email_alias ORDER BY id", (RowCallbackHandler) rs -> {
        PersonRow p = people.get(rs.getLong(1));
        if (p != null) byEmail.putIfAbsent(rs.getString(2).toLowerCase(), p);
      });
      directory.values().forEach((id, row) -> {
        PersonRow p = byEmail.get(String.valueOf(row.get("Mail")).toLowerCase());
        if (p != null) directoryIdOf.put(p.id(), id);
      });
      movements = readMovements(this);
      changes = readChanges(this);
    }

    PersonRow personOfRow(Map<String, String> row, String mailColumn) {
      return row == null ? null : byEmail.get(String.valueOf(row.get(mailColumn)).toLowerCase());
    }
  }

  // --- Endpoints -----------------------------------------------------------------------------

  @GetMapping("/overview")
  public Map<String, Object> overview(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    Snapshot s = new Snapshot();
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("managerIssues", managerIssues(s, q));
    out.put("missingHours", q.personId() == null ? missingHours() : List.of());
    out.put("identities", q.personId() == null ? identities(s) : List.of());
    out.put("diagnostics", diagnostics(s, q));
    out.put("movements", mine(s.movements, q));
    out.put("synchronization", synchronization(s));
    out.put("changes", changesOf(s, q));
    return out;
  }

  @GetMapping("/changes")
  public Map<String, Object> changes(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    Snapshot s = new Snapshot();
    List<Map<String, Object>> changes = changesOf(s, q);
    Map<String, Object> sync = synchronization(s);
    if (q.personId() != null) {
      // Totals of the listed changes only, so that they still add up.
      sync.put("added", changes.stream().filter(c -> "ADDED".equals(c.get("changeType"))).count());
      sync.put("removed", changes.stream().filter(c -> "REMOVED".equals(c.get("changeType"))).count());
      sync.put("modified", changes.stream().filter(c -> "MODIFIED".equals(c.get("changeType"))).count());
    }
    return Map.of("query", q.query(), "synchronization", sync, "changes", changes);
  }

  @GetMapping("/movements")
  public Map<String, Object> movements(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    return Map.of("query", q.query(), "movements", mine(new Snapshot().movements, q));
  }

  @GetMapping("/import-diagnostics")
  public Map<String, Object> importDiagnostics(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    return Map.of("query", q.query(), "diagnostics", diagnostics(new Snapshot(), q));
  }

  @GetMapping("/unresolved-identities")
  public Map<String, Object> unresolvedIdentities(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    return Map.of("query", q.query(),
        "identities", q.personId() == null ? identities(new Snapshot()) : List.of());
  }

  @GetMapping("/missing-hours")
  public Map<String, Object> missingHours(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    return Map.of("query", q.query(), "missingHours", q.personId() == null ? missingHours() : List.of());
  }

  @GetMapping("/manager-references")
  public Map<String, Object> managerReferences(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    return Map.of("query", q.query(), "managerIssues", managerIssues(new Snapshot(), q));
  }

  /** One movement, its directory change and whether earlier learning records stayed linked. */
  @GetMapping("/change-evidence")
  public Map<String, Object> changeEvidence(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    Snapshot s = new Snapshot();
    Map<String, Object> movement = s.movements.stream()
        .filter(m -> movementId.equalsIgnoreCase((String) m.get("movementId"))).findFirst()
        .orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND, "unknown movement"));
    Map<String, Object> change = null;
    if (!"UNCHANGED".equals(movement.get("movementType"))) {
      change = s.changes.stream()
          .filter(c -> movement.get("movementId").equals(c.get("movementId"))).findFirst().orElse(null);
    }
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("movement", mine(List.of(movement), new Request(Map.of(), null)).get(0));
    out.put("change", change);
    out.put("continuity", continuity(s, movement));
    return out;
  }

  /** Movements of one directory record or employee, oldest first. */
  @GetMapping("/record-history")
  public Map<String, Object> recordHistory(@RequestParam String scope,
      @RequestParam(required = false) String referenceDate,
      @RequestParam(required = false) String employeeId,
      @RequestParam(required = false) String movementId,
      @RequestParam(required = false) String externalId) {
    Request q = request(scope, referenceDate, employeeId, movementId, externalId);
    Snapshot s = new Snapshot();
    PersonRow person = q.personId() == null ? null : s.people.get(q.personId());
    if (person == null && externalId != null) {
      Map<String, String> row = s.directory.values().get(externalId.trim());
      if (row == null) row = s.previous.values().get(externalId.trim());
      person = s.personOfRow(row, row != null && row.containsKey("Mail") ? "Mail" : "Email");
    }
    if (person == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "unknown record");
    String code = person.learnovaCode();
    List<Map<String, Object>> events = new ArrayList<>();
    for (var m : s.movements) {
      if (!code.equals(m.get("employeeId"))) continue;
      Map<String, Object> e = new LinkedHashMap<>();
      e.put("eventId", m.get("movementId"));
      e.put("effectiveDate", m.get("effectiveDate"));
      e.put("movementId", m.get("movementId"));
      e.put("movementType", m.get("movementType"));
      e.put("fields", m.get("fields"));
      e.put("source", m.get("source"));
      events.add(e);
    }
    String id = externalId != null ? externalId.trim()
        : Objects.requireNonNullElse(s.directoryIdOf.get(person.id()), code);
    Map<String, Object> out = new LinkedHashMap<>();
    out.put("query", q.query());
    out.put("externalId", id);
    out.put("employeeId", code);
    out.put("events", events);
    return out;
  }

  // --- Directory ---------------------------------------------------------------------------

  private Map<String, Object> synchronization(Snapshot s) {
    long added = s.changes.stream().filter(c -> "ADDED".equals(c.get("changeType"))).count();
    long removed = s.changes.stream().filter(c -> "REMOVED".equals(c.get("changeType"))).count();
    long modified = s.changes.stream().filter(c -> "MODIFIED".equals(c.get("changeType"))).count();
    long survivors = s.directory.rowOf().size() - added;
    Map<String, Object> sync = new LinkedHashMap<>();
    sync.put("synchronizationId", "IFCAM-SYNC-" + refs.referenceDate());
    // The directory is computed for the reference date.
    sync.put("completedOn", refs.referenceDate());
    sync.put("columnCount", 28);
    sync.put("added", added);
    sync.put("removed", removed);
    sync.put("modified", modified);
    sync.put("unchanged", Math.max(0, survivors - modified));
    sync.put("source", new Source(CHANGE_REPORT, null, "IFCAM-SYNC-" + refs.referenceDate(),
        "DIRECTORY_RECORD", null));
    return sync;
  }

  /** The change report, one change per directory record, with the record on each side. */
  private List<Map<String, Object>> readChanges(Snapshot s) {
    Map<String, Map<String, Object>> byRecord = new LinkedHashMap<>();
    Map<Long, String> movementOf = new HashMap<>();
    for (var m : s.movements) {
      Object code = m.get("employeeId");
      persons.findByCode(String.valueOf(code)).ifPresent(p -> movementOf.putIfAbsent(p.id(), (String) m.get("movementId")));
    }
    Path report = Path.of(outputDir, CHANGE_REPORT);
    if (!Files.exists(report)) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "the directory was not synchronized yet");
    }
    try (CsvReader rdr = new CsvReader(report, ',')) {
      for (Iterator<CSVRecord> it = rdr.iterator(); it.hasNext(); ) {
        CSVRecord r = it.next();
        String id = r.get("ExternalId");
        String action = r.get("Action");
        Map<String, Object> change = byRecord.computeIfAbsent(id, k -> {
          Map<String, Object> c = new LinkedHashMap<>();
          c.put("changeId", "CHG-" + k);
          c.put("changeType", action.toUpperCase());
          c.put("externalId", k);
          c.put("fields", new ArrayList<Map<String, Object>>());
          return c;
        });
        if ("Modified".equals(action) && !Objects.equals(r.get("Before"), r.get("After"))) {
          @SuppressWarnings("unchecked")
          var fields = (List<Map<String, Object>>) change.get("fields");
          Map<String, Object> f = new LinkedHashMap<>();
          String field = r.get("Field");
          boolean personal = PERSONAL_FIELDS.contains(field);
          // Contact details and names are masked; the cited records contain them.
          f.put("field", field);
          f.put("before", personal ? (r.get("Before").isBlank() ? "" : "[masked]") : r.get("Before"));
          f.put("after", personal ? (r.get("After").isBlank() ? "" : "[changed]") : r.get("After"));
          fields.add(f);
        }
      }
    } catch (IOException e) {
      throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "the change report cannot be read");
    }
    List<Map<String, Object>> out = new ArrayList<>();
    for (var change : byRecord.values()) {
      String id = (String) change.get("externalId");
      String type = (String) change.get("changeType");
      PersonRow person = "REMOVED".equals(type)
          ? s.personOfRow(s.previous.values().get(id), "Email")
          : s.personOfRow(s.directory.values().get(id), "Mail");
      change.put("employeeId", person == null ? null : person.learnovaCode());
      change.put("movementId", person == null ? null : movementOf.get(person.id()));
      change.put("previousSource", "ADDED".equals(type) ? null
          : new Source(PREVIOUS, s.previous.rowOf().get(id), id, "DIRECTORY_RECORD", null));
      change.put("currentSource", "REMOVED".equals(type) ? null
          : new Source(DIRECTORY, s.directory.rowOf().get(id), id, "DIRECTORY_RECORD", null));
      if ("MODIFIED".equals(type) && ((List<?>) change.get("fields")).isEmpty()) continue;
      out.add(change);
    }
    return out;
  }

  private List<Map<String, Object>> changesOf(Snapshot s, Request q) {
    if (q.personId() == null) return s.changes;
    String code = s.people.get(q.personId()).learnovaCode();
    return s.changes.stream().filter(c -> code.equals(c.get("employeeId"))).toList();
  }

  // --- Movements ---------------------------------------------------------------------------

  private List<Map<String, Object>> readMovements(Snapshot s) {
    Set<String> applied = Set.copyOf(jdbc.queryForList("SELECT movement_id FROM movement_applied", String.class));
    Map<String, Long> personOf = new HashMap<>();
    jdbc.query("SELECT movement_id, person_id FROM movement_applied WHERE person_id IS NOT NULL",
        (RowCallbackHandler) rs -> personOf.put(rs.getString(1), rs.getLong(2)));
    List<Map<String, Object>> out = new ArrayList<>();
    try (CsvReader rdr = new CsvReader(Path.of(inputDir, MOVEMENTS), ',')) {
      for (Iterator<CSVRecord> it = rdr.iterator(); it.hasNext(); ) {
        CSVRecord r = it.next();
        String id = r.get("MovementID").trim();
        Long personId = personOf.get(id);
        PersonRow p = personId == null ? null : s.people.get(personId);
        String before = blank(r.get("EmployeeExternalIDBefore"));
        String after = p == null || !p.isActiveOn(refs.referenceDate()) ? null : s.directoryIdOf.get(p.id());
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("movementId", id);
        m.put("movementType", MOVEMENT_TYPES.getOrDefault(r.get("Scenario").trim(), "EMPLOYEE_DATA_CHANGE"));
        m.put("employeeId", p == null ? null : p.learnovaCode());
        m.put("effectiveDate", LocalDate.parse(r.get("EffectiveDate").trim()));
        m.put("applied", applied.contains(id));
        m.put("externalIdBefore", before);
        m.put("externalIdAfter", after);
        m.put("source", new Source(MOVEMENTS, (int) r.getRecordNumber() + 1, id, "EMPLOYEE_MOVEMENT", id));
        // Used by the record history only, and removed from movement responses.
        m.put("fields", fieldChanges(r.get("BeforeJSON"), r.get("AfterJSON")));
        m.put("emailBefore", blank(r.get("EmployeeEmailBefore")));
        out.add(m);
      }
    } catch (IOException e) {
      throw new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "the movements cannot be read");
    }
    return out;
  }

  /** Fields whose value differs between BeforeJSON and AfterJSON. Emails are left out. */
  private List<Map<String, Object>> fieldChanges(String beforeJson, String afterJson) {
    List<Map<String, Object>> out = new ArrayList<>();
    try {
      JsonNode before = json.readTree(beforeJson == null || beforeJson.isBlank() ? "{}" : beforeJson);
      JsonNode after = json.readTree(afterJson == null || afterJson.isBlank() ? "{}" : afterJson);
      for (Iterator<String> it = after.fieldNames(); it.hasNext(); ) {
        String field = it.next();
        if (field.toLowerCase().contains("email") || field.equals("Full Name") || field.equals("Short Name")
            || field.equals("Manager")) continue;
        String b = before.hasNonNull(field) ? before.get(field).asText() : null;
        String a = after.hasNonNull(field) ? after.get(field).asText() : null;
        if (Objects.equals(a, b)) continue;
        Map<String, Object> f = new LinkedHashMap<>();
        f.put("field", field);
        f.put("before", b);
        f.put("after", a);
        out.add(f);
      }
    } catch (IOException e) {
      // An unreadable movement has no field details.
    }
    return out;
  }

  private static List<Map<String, Object>> mine(List<Map<String, Object>> movements, Request q) {
    List<Map<String, Object>> out = new ArrayList<>();
    for (var m : movements) {
      if (q.query().get("employeeId") != null && !q.query().get("employeeId").equals(m.get("employeeId"))) continue;
      if (q.query().get("movementId") != null
          && !String.valueOf(q.query().get("movementId")).equalsIgnoreCase((String) m.get("movementId"))) continue;
      Map<String, Object> copy = new LinkedHashMap<>(m);
      copy.remove("fields");
      copy.remove("emailBefore");
      out.add(copy);
    }
    return out;
  }

  private Map<String, Object> continuity(Snapshot s, Map<String, Object> movement) {
    String email = (String) movement.get("emailBefore");
    Object code = movement.get("employeeId");
    if (email == null || code == null) return null;
    PersonRow person = persons.findByCode(String.valueOf(code)).orElse(null);
    if (person == null) return null;
    Long before = jdbc.queryForObject(
        "SELECT COUNT(*) FROM learning_activity WHERE person_email = ?", Long.class, email.toLowerCase());
    Long linked = jdbc.queryForObject(
        "SELECT COUNT(*) FROM learning_activity WHERE person_email = ? AND person_id = ?",
        Long.class, email.toLowerCase(), person.id());
    Map<String, Object> c = new LinkedHashMap<>();
    c.put("historyRecordsBefore", before == null ? 0 : before);
    c.put("historyRecordsLinked", linked == null ? 0 : linked);
    c.put("source", new Source("learning_activity", null, "continuity:" + movement.get("movementId"),
        "LEARNING_ACTIVITY", (String) movement.get("movementId")));
    return c;
  }

  // --- Exceptions --------------------------------------------------------------------------

  /** Manager references of the previous directory to unknown records, and of the HR register. */
  private List<Map<String, Object>> managerIssues(Snapshot s, Request q) {
    List<Map<String, Object>> out = new ArrayList<>();
    String wanted = q.personId() == null ? null : s.people.get(q.personId()).learnovaCode();
    s.previous.values().forEach((id, row) -> {
      String manager = blank(row.get("ManagerExternalId"));
      if (manager == null || s.previous.values().containsKey(manager)) return;
      PersonRow p = s.personOfRow(row, "Email");
      String code = p == null ? null : p.learnovaCode();
      if (wanted != null && !wanted.equals(code)) return;
      Map<String, String> now = s.directory.values().get(id);
      out.add(issue(out.size(), id, code, "NOT_FOUND", manager,
          now != null && PRM_FALLBACK.equals(now.get("ManagerExternalId#")),
          new Source(PREVIOUS, s.previous.rowOf().get(id), id, "DIRECTORY_RECORD", null)));
    });
    LocalDate ref = refs.referenceDate();
    for (PersonRow p : s.people.values().stream().sorted((a, b) -> Long.compare(a.id(), b.id())).toList()) {
      if (!p.isActiveOn(ref) || p.managerEmail() == null) continue;
      if (wanted != null && !wanted.equals(p.learnovaCode())) continue;
      PersonRow manager = s.byEmail.get(p.managerEmail().toLowerCase());
      String reason = manager == null ? "NOT_FOUND"
          : manager.id() == p.id() ? "SELF_REFERENCE"
          : !manager.isActiveOn(ref) ? "INACTIVE" : null;
      if (reason == null) continue;
      String id = s.directoryIdOf.getOrDefault(p.id(), p.learnovaCode());
      Map<String, String> now = s.directory.values().get(id);
      Source source = p.sourceRow() == null ? new Source("person", null, p.learnovaCode(), "HR_RECORD", null)
          : new Source(AgentComplianceController.HR_FILE, p.sourceRow(), p.learnovaCode(), "HR_RECORD", null);
      // The unknown manager's email is personal data: it is not returned.
      out.add(issue(out.size(), id, p.learnovaCode(), reason, null,
          now != null && PRM_FALLBACK.equals(now.get("ManagerExternalId#")), source));
    }
    return out;
  }

  private static Map<String, Object> issue(int n, String externalId, String employeeId, String reason,
                                           String reference, boolean fallback, Source source) {
    Map<String, Object> i = new LinkedHashMap<>();
    i.put("issueId", "MGR-" + (n + 1));
    i.put("externalId", externalId);
    i.put("employeeId", employeeId);
    i.put("reason", reason);
    i.put("managerReference", reference);
    i.put("fallbackApplied", fallback);
    i.put("source", source);
    return i;
  }

  /** Activity rows without observed hours, by provider: unknown, not zero. */
  private List<Map<String, Object>> missingHours() {
    Map<String, List<Source>> byProvider = new TreeMap<>();
    jdbc.query("""
        SELECT source, source_file, source_row, source_natural_key FROM learning_activity
        WHERE observed_hours IS NULL ORDER BY id
        """, (RowCallbackHandler) rs -> byProvider.computeIfAbsent(rs.getString(1), k -> new ArrayList<>())
        .add(new Source(rs.getString(2), (Integer) rs.getObject(3), rs.getString(4), "LEARNING_ACTIVITY", null)));
    List<Map<String, Object>> out = new ArrayList<>();
    byProvider.forEach((provider, sources) -> out.add(Map.of("provider", provider,
        "affectedRecords", sources.size(), "sources", sources.subList(0, Math.min(MAX_SOURCES, sources.size())))));
    return out;
  }

  /** Records that belong to no confirmed person. No name or email is returned. */
  private List<Map<String, Object>> identities(Snapshot s) {
    List<Map<String, Object>> out = new ArrayList<>();
    Map<String, List<Source>> unresolved = new TreeMap<>();
    Map<String, String> reasonOf = new HashMap<>();
    jdbc.query("""
        SELECT person_email, resolution, source_file, source_row, source_natural_key
        FROM learning_activity WHERE resolution IN ('UNMATCHED', 'CONFLICT') ORDER BY person_email, id
        """, (RowCallbackHandler) rs -> {
          String key = String.valueOf(rs.getString(1));
          unresolved.computeIfAbsent(key, k -> new ArrayList<>()).add(new Source(rs.getString(3),
              (Integer) rs.getObject(4), rs.getString(5), "LEARNING_ACTIVITY", null));
          reasonOf.put(key, "CONFLICT".equals(rs.getString(2)) ? "AMBIGUOUS" : "NO_MATCH");
        });
    unresolved.forEach((key, sources) -> {
      String reason = reasonOf.get(key);
      out.add(identity("IDN-" + (out.size() + 1), reason, "AMBIGUOUS".equals(reason) ? 2 : 0, sources));
    });
    // Provider codes that differ from the HR code of the person linked by email.
    List<Source> conflicts = jdbc.query("""
        SELECT d.file_name, d.row_number FROM diagnostic d
        WHERE d.code = 'identity.code_conflict'
          AND d.import_run_id = (SELECT MAX(id) FROM import_run WHERE file_name = d.file_name)
        ORDER BY d.row_number
        """, (rs, i) -> new Source(rs.getString(1), (Integer) rs.getObject(2),
            rs.getString(1) + "#" + rs.getObject(2), "IMPORT_DIAGNOSTIC", null));
    for (Source c : conflicts) out.add(identity("IDN-" + (out.size() + 1), "CONFLICTING", 1, List.of(c)));
    // Directory records of the previous file that match nobody in HR, kept with an exception.
    for (String externalId : syncExceptions("ifcam.absent_from_hr")) {
      Integer row = s.previous.rowOf().get(externalId);
      out.add(identity("IDN-" + (out.size() + 1), "NO_MATCH", 0,
          List.of(new Source(PREVIOUS, row, externalId, "DIRECTORY_RECORD", null))));
    }
    return out;
  }

  private static Map<String, Object> identity(String id, String reason, int candidates, List<Source> sources) {
    Map<String, Object> i = new LinkedHashMap<>();
    i.put("identityId", id);
    i.put("reason", reason);
    i.put("candidateCount", candidates);
    i.put("affectedRecords", sources.size());
    i.put("sources", sources.subList(0, Math.min(MAX_SOURCES, sources.size())));
    return i;
  }

  private List<String> syncExceptions(String code) {
    return jdbc.queryForList("""
        SELECT details->>'externalId' FROM diagnostic d
        WHERE d.code = ? AND d.import_run_id = (SELECT MAX(id) FROM import_run WHERE file_name = ?)
        ORDER BY 1
        """, String.class, code, DIRECTORY);
  }

  /** Missing fields, unsupported business units and partial provider coverage. */
  private List<Map<String, Object>> diagnostics(Snapshot s, Request q) {
    List<Map<String, Object>> out = new ArrayList<>();
    LocalDate ref = refs.referenceDate();
    BuDirectory bus = BuDirectory.load(jdbc);
    for (PersonRow p : s.people.values().stream().sorted((a, b) -> Long.compare(a.id(), b.id())).toList()) {
      if (!p.isActiveOn(ref) || (q.personId() != null && q.personId() != p.id())) continue;
      String bu = bus.canonical(p.businessUnit());
      if (bu != null && bus.isSupported(bu)) continue;
      Source source = p.sourceRow() == null ? new Source("person", null, p.learnovaCode(), "HR_RECORD", null)
          : new Source(AgentComplianceController.HR_FILE, p.sourceRow(), p.learnovaCode(), "HR_RECORD", null);
      out.add(diagnostic(out.size(), bu == null ? "MISSING_FIELD" : "UNSUPPORTED_BUSINESS_UNIT", 1,
          "Business Unit", bu, null, null, null, s.directoryIdOf.get(p.id()), p.learnovaCode(), source));
    }
    if (q.personId() != null) return out;
    jdbc.query("""
        SELECT d.file_name, d.row_number FROM diagnostic d
        WHERE d.code = 'ifcam.success_without_completion'
          AND d.import_run_id = (SELECT MAX(id) FROM import_run WHERE file_name = d.file_name)
        ORDER BY d.row_number
        """, (RowCallbackHandler) rs -> out.add(diagnostic(out.size(), "MISSING_FIELD", 1,
            "Date de la première complétude", null, "IFCAM", null, null, null, null,
            new Source(rs.getString(1), (Integer) rs.getObject(2), rs.getString(1) + "#" + rs.getObject(2),
                "IMPORT_DIAGNOSTIC", null))));
    LocalDate start = refs.reportingIntervalStart();
    LocalDate end = refs.reportingIntervalEnd();
    jdbc.query("""
        SELECT source, MIN(activity_date), MAX(activity_date), COUNT(*), MIN(source_file)
        FROM learning_activity WHERE activity_date IS NOT NULL GROUP BY source ORDER BY source
        """, (RowCallbackHandler) rs -> {
          LocalDate from = rs.getDate(2).toLocalDate();
          LocalDate to = rs.getDate(3).toLocalDate();
          // Only providers whose data does not cover the reporting interval.
          if (!from.isAfter(start) && !to.isBefore(end)) return;
          out.add(diagnostic(out.size(), "PARTIAL_COVERAGE", rs.getInt(4), null, null,
              rs.getString(1), from.isBefore(start) ? start : from, to, null, null,
              new Source(rs.getString(5), null, "coverage:" + rs.getString(1), "IMPORT_DIAGNOSTIC", null)));
        });
    return out;
  }

  private static Map<String, Object> diagnostic(int n, String code, int affected, String field,
                                                String value, String provider, LocalDate from,
                                                LocalDate to, String externalId, String employeeId,
                                                Source source) {
    Map<String, Object> d = new LinkedHashMap<>();
    d.put("diagnosticId", "DIAG-" + (n + 1));
    d.put("code", code);
    d.put("affectedRecords", affected);
    d.put("field", field);
    d.put("value", value);
    d.put("provider", provider);
    d.put("coveredFrom", from);
    d.put("coveredTo", to);
    d.put("externalId", externalId);
    d.put("employeeId", employeeId);
    d.put("source", source);
    return d;
  }

  private static String blank(String s) {
    return s == null || s.isBlank() ? null : s.trim();
  }
}

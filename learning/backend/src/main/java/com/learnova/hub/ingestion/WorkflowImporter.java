package com.learnova.hub.ingestion;

import com.learnova.hub.approval.ApprovalService;
import java.io.IOException;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.apache.commons.csv.CSVRecord;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/**
 * Seeded workflow records: assignments, training requests and their approval decisions,
 * certifications, platform access and learning path assignments. Each is upserted on its source
 * identifier; records of people who cannot be identified are kept with resolution UNMATCHED or
 * CONFLICT and a diagnostic.
 */
@Service
public class WorkflowImporter {
  public static final String ASSIGNMENTS = "Training_Assignments.csv";
  public static final String REQUESTS = "Training_Requests.csv";
  public static final String APPROVALS = "Training_Approvals.csv";
  public static final String CERTIFICATIONS = "Certifications.csv";
  public static final String ACCESS = "Platform_Access.csv";
  public static final String PATH_ASSIGNMENTS = "Learning_Path_Assignments.csv";

  private static final Set<String> ASSIGNMENT_TYPES = Set.of("Mandatory", "Recommendation", "Voluntary");
  private static final Set<String> STAGES = Set.of("Manager", "Training", "Finance");
  private static final Set<String> DECISIONS = Set.of("Approved", "Rejected");

  private final JdbcTemplate jdbc;
  private final ApprovalService approvals;

  public WorkflowImporter(JdbcTemplate jdbc, ApprovalService approvals) {
    this.jdbc = jdbc;
    this.approvals = approvals;
  }

  public ImportRun.Summary importAssignments(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, ASSIGNMENTS);
    Set<String> courses = courses();
    for (CSVRecord r : records(dir, ASSIGNMENTS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "AssignmentID");
      String course = Values.text(r, "CourseID");
      String type = Values.text(r, "Type");
      if (id == null || course == null || type == null) {
        run.rejectRow();
        run.error("assignment.incomplete", "AssignmentID, CourseID or Type is missing", row, null);
        continue;
      }
      if (!ASSIGNMENT_TYPES.contains(type)) {
        run.warn("assignment.unknown_type", "Unknown type; not treated as mandatory", row,
            Map.of("type", type));
      }
      if (!courses.contains(course)) {
        run.warn("assignment.unknown_course", "The course is not in the catalogue", row,
            Map.of("courseId", course));
      }
      boolean mandatory = "Mandatory".equals(type);
      var target = Values.isoDate(Values.text(r, "TargetDate"));
      if (mandatory && target == null) {
        run.warn("assignment.mandatory_without_target", "A mandatory assignment has no target date",
            row, Map.of("assignmentId", id));
      }
      var assigned = Values.isoDate(Values.text(r, "AssignedDate"));
      String email = Values.email(Values.text(r, "EmployeeEmail"));
      IdentityIndex.Match match = resolve(run, row, identity, email);
      jdbc.update("""
          INSERT INTO assignment(assignment_uid, person_id, course_id, mandatory, assigned_at,
            target_date, source, status, employee_email, assignment_type, resolution, source_file,
            source_row)
          VALUES (?,?,?,?,COALESCE(?, now()),?,?,'Active',?,?,?,?,?)
          ON CONFLICT (assignment_uid) DO UPDATE SET person_id = EXCLUDED.person_id,
            course_id = EXCLUDED.course_id, mandatory = EXCLUDED.mandatory,
            assigned_at = EXCLUDED.assigned_at, target_date = EXCLUDED.target_date,
            employee_email = EXCLUDED.employee_email, assignment_type = EXCLUDED.assignment_type,
            resolution = EXCLUDED.resolution, source_file = EXCLUDED.source_file,
            source_row = EXCLUDED.source_row
          """,
          id, match.personId(), course, mandatory, Values.startOf(assigned), Values.sql(target),
          Values.text(r, "Provenance"), email, type, match.resolution().name(), ASSIGNMENTS, row);
      count(run, match);
    }
    return run.finish();
  }

  public ImportRun.Summary importRequests(Path dir, IdentityIndex identity) throws IOException {
    ImportRun run = ImportRun.start(jdbc, REQUESTS);
    for (CSVRecord r : records(dir, REQUESTS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "RequestID");
      var created = Values.isoDate(Values.text(r, "RequestDate"));
      if (id == null || created == null) {
        run.rejectRow();
        run.error("request.incomplete", "RequestID or RequestDate is missing", row, null);
        continue;
      }
      String email = Values.email(Values.text(r, "EmployeeEmail"));
      IdentityIndex.Match match = resolve(run, row, identity, email);
      // `state` is derived from the decisions once they are imported.
      jdbc.update("""
          INSERT INTO training_request(request_id, person_id, course_id, created_at, cost_eur,
            justification, state, employee_email, currency, source_state, resolution, source_file,
            source_row)
          VALUES (?,?,?,?,?,?,'Pending',?,?,?,?,?,?)
          ON CONFLICT (request_id) DO UPDATE SET person_id = EXCLUDED.person_id,
            course_id = EXCLUDED.course_id, created_at = EXCLUDED.created_at,
            cost_eur = EXCLUDED.cost_eur, justification = EXCLUDED.justification,
            employee_email = EXCLUDED.employee_email, currency = EXCLUDED.currency,
            source_state = EXCLUDED.source_state, resolution = EXCLUDED.resolution,
            source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
          """,
          id, match.personId(), Values.text(r, "CourseID"), Values.startOf(created),
          Values.decimal(Values.text(r, "CostEUR")), Values.text(r, "Justification"), email,
          Values.text(r, "Currency"), Values.text(r, "State"), match.resolution().name(), REQUESTS,
          row);
      count(run, match);
    }
    return run.finish();
  }

  /** Decisions of the seeded requests. They identify roles, not people (§5.10). */
  public ImportRun.Summary importApprovals(Path dir) throws IOException {
    ImportRun run = ImportRun.start(jdbc, APPROVALS);
    Set<String> requests = new HashSet<>(
        jdbc.queryForList("SELECT request_id FROM training_request", String.class));
    for (CSVRecord r : records(dir, APPROVALS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "ApprovalID");
      String request = Values.text(r, "RequestID");
      String stage = Values.text(r, "Role");
      String decision = Values.text(r, "Decision");
      var decided = Values.isoDate(Values.text(r, "DecisionDate"));
      if (id == null || request == null || !STAGES.contains(stage) || !DECISIONS.contains(decision)
          || decided == null) {
        run.rejectRow();
        run.error("approval.incomplete", "Approval ID, request, role, decision or date is missing"
            + " or invalid", row, null);
        continue;
      }
      if (!requests.contains(request)) {
        run.rejectRow();
        run.error("approval.unknown_request", "The decision refers to an unknown request", row,
            Map.of("requestId", request));
        continue;
      }
      String sequence = Values.text(r, "Sequence");
      jdbc.update("""
          INSERT INTO approval_decision(approval_id, request_id, stage, decided_role, decided_at,
            decision, reason, sequence, source_file, source_row)
          VALUES (?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT (approval_id) DO UPDATE SET request_id = EXCLUDED.request_id,
            stage = EXCLUDED.stage, decided_role = EXCLUDED.decided_role,
            decided_at = EXCLUDED.decided_at, decision = EXCLUDED.decision,
            reason = EXCLUDED.reason, sequence = EXCLUDED.sequence,
            source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
          """,
          id, request, stage, stage, Values.startOf(decided), decision,
          Values.text(r, "Provenance"), sequence == null ? null : Integer.valueOf(sequence),
          APPROVALS, row);
      run.importRow();
    }
    deriveStates(run);
    return run.finish();
  }

  /** Pending, Approved or Rejected, from the decision history only (§5.10). */
  private void deriveStates(ImportRun run) {
    List<Map<String, Object>> rows =
        jdbc.queryForList("SELECT request_id, source_state FROM training_request");
    for (Map<String, Object> request : rows) {
      String id = (String) request.get("request_id");
      String stage = approvals.stageOf(id);
      String state = "Approved".equals(stage) || "Rejected".equals(stage) ? stage : "Pending";
      jdbc.update("UPDATE training_request SET state = ? WHERE request_id = ?", state, id);
      Object given = request.get("source_state");
      if (given != null && !state.equals(given)) {
        run.warn("request.state_mismatch", "The file's state differs from the decision history;"
            + " the history is used", null, Map.of("requestId", id, "fileState", given,
                "derivedState", state));
      }
    }
  }

  public ImportRun.Summary importCertifications(Path dir, IdentityIndex identity)
      throws IOException {
    ImportRun run = ImportRun.start(jdbc, CERTIFICATIONS);
    for (CSVRecord r : records(dir, CERTIFICATIONS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "CertificationID");
      String email = Values.email(Values.text(r, "EmployeeEmail"));
      String name = Values.text(r, "Name");
      String state = Values.text(r, "ValidationState");
      if (id == null || email == null || name == null || state == null) {
        run.rejectRow();
        run.error("certification.incomplete", "ID, employee, name or validation state is missing",
            row, null);
        continue;
      }
      var obtained = Values.isoDate(Values.text(r, "ObtainedDate"));
      var expires = Values.isoDate(Values.text(r, "ExpirationDate"));
      if (obtained != null && expires != null && expires.isBefore(obtained)) {
        run.warn("certification.expires_before_obtained", "Expiry precedes the obtained date", row,
            Map.of("certificationId", id));
      }
      IdentityIndex.Match match = resolve(run, row, identity, email);
      Boolean relevant = Values.bool(Values.text(r, "RoleRelevant"));
      jdbc.update("""
          INSERT INTO certification(certification_id, person_id, employee_email, name, issuer,
            obtained_date, expiration_date, role_relevant, validation_state, evidence_reference,
            cost_eur, provenance, resolution, source_file, source_row)
          VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT (certification_id) DO UPDATE SET person_id = EXCLUDED.person_id,
            employee_email = EXCLUDED.employee_email, name = EXCLUDED.name,
            issuer = EXCLUDED.issuer, obtained_date = EXCLUDED.obtained_date,
            expiration_date = EXCLUDED.expiration_date, role_relevant = EXCLUDED.role_relevant,
            validation_state = EXCLUDED.validation_state,
            evidence_reference = EXCLUDED.evidence_reference, cost_eur = EXCLUDED.cost_eur,
            provenance = EXCLUDED.provenance, resolution = EXCLUDED.resolution,
            source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
          """,
          id, match.personId(), email, name, Values.text(r, "Issuer"), Values.sql(obtained),
          Values.sql(expires), Boolean.TRUE.equals(relevant), state,
          Values.text(r, "EvidenceReference"), Values.decimal(Values.text(r, "CostEUR")),
          Values.text(r, "Provenance"), match.resolution().name(), CERTIFICATIONS, row);
      count(run, match);
    }
    return run.finish();
  }

  /** Entitlements only; activity never grants access (§5.14). */
  public ImportRun.Summary importPlatformAccess(Path dir, IdentityIndex identity)
      throws IOException {
    ImportRun run = ImportRun.start(jdbc, ACCESS);
    for (CSVRecord r : records(dir, ACCESS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "AccessID");
      String email = Values.email(Values.text(r, "EmployeeEmail"));
      String provider = Values.text(r, "Provider");
      String state = Values.text(r, "State");
      if (id == null || email == null || provider == null || state == null) {
        run.rejectRow();
        run.error("access.incomplete", "ID, employee, provider or state is missing", row, null);
        continue;
      }
      IdentityIndex.Match match = resolve(run, row, identity, email);
      jdbc.update("""
          INSERT INTO platform_access(access_id, employee_email, provider, state, renewal_date,
            provenance, person_id, resolution, source_file, source_row)
          VALUES (?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT (access_id) DO UPDATE SET employee_email = EXCLUDED.employee_email,
            provider = EXCLUDED.provider, state = EXCLUDED.state,
            renewal_date = EXCLUDED.renewal_date, provenance = EXCLUDED.provenance,
            person_id = EXCLUDED.person_id, resolution = EXCLUDED.resolution,
            source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
          """,
          id, email, provider, state, Values.sql(Values.isoDate(Values.text(r, "RenewalDate"))),
          Values.text(r, "Provenance"), match.personId(), match.resolution().name(), ACCESS, row);
      count(run, match);
    }
    return run.finish();
  }

  public ImportRun.Summary importPathAssignments(Path dir, IdentityIndex identity)
      throws IOException {
    ImportRun run = ImportRun.start(jdbc, PATH_ASSIGNMENTS);
    Set<String> paths = new HashSet<>(jdbc.queryForList("SELECT path_id FROM learning_path", String.class));
    for (CSVRecord r : records(dir, PATH_ASSIGNMENTS)) {
      int row = (int) r.getRecordNumber() + 1;
      run.countRow();
      String id = Values.text(r, "PathAssignmentID");
      String email = Values.email(Values.text(r, "EmployeeEmail"));
      String path = Values.text(r, "PathID");
      if (id == null || email == null || path == null) {
        run.rejectRow();
        run.error("path_assignment.incomplete", "ID, employee or path is missing", row, null);
        continue;
      }
      if (!paths.contains(path)) {
        run.warn("path_assignment.unknown_path", "The learning path is unknown", row,
            Map.of("pathId", path));
      }
      IdentityIndex.Match match = resolve(run, row, identity, email);
      jdbc.update("""
          INSERT INTO path_assignment(path_assignment_id, employee_email, path_id, assigned_date,
            target_date, provenance, person_id, resolution, source_file, source_row)
          VALUES (?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT (path_assignment_id) DO UPDATE SET employee_email = EXCLUDED.employee_email,
            path_id = EXCLUDED.path_id, assigned_date = EXCLUDED.assigned_date,
            target_date = EXCLUDED.target_date, provenance = EXCLUDED.provenance,
            person_id = EXCLUDED.person_id, resolution = EXCLUDED.resolution,
            source_file = EXCLUDED.source_file, source_row = EXCLUDED.source_row
          """,
          id, email, path, Values.sql(Values.isoDate(Values.text(r, "AssignedDate"))),
          Values.sql(Values.isoDate(Values.text(r, "TargetDate"))), Values.text(r, "Provenance"),
          match.personId(), match.resolution().name(), PATH_ASSIGNMENTS, row);
      count(run, match);
    }
    return run.finish();
  }

  private IdentityIndex.Match resolve(ImportRun run, int row, IdentityIndex identity, String email) {
    IdentityIndex.Match match = identity.resolve(email);
    if (!match.resolved()) {
      run.warn("identity." + match.resolution().name().toLowerCase(),
          "The employee's email identifies no single current person", row,
          Map.of("email", String.valueOf(email)));
    }
    return match;
  }

  private static void count(ImportRun run, IdentityIndex.Match match) {
    if (match.resolved()) run.importRow(); else run.unresolveRow();
  }

  private Set<String> courses() {
    return new HashSet<>(jdbc.queryForList("SELECT course_id FROM course", String.class));
  }

  private static List<CSVRecord> records(Path dir, String file) throws IOException {
    try (CsvReader rdr = new CsvReader(dir.resolve(file), ',')) {
      List<CSVRecord> out = new java.util.ArrayList<>();
      rdr.iterator().forEachRemaining(out::add);
      return out;
    }
  }
}

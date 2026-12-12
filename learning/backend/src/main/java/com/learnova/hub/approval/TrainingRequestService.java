package com.learnova.hub.approval;

import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.function.Predicate;

/**
 * Training requests as each role sees them (§5.10): an employee's own requests, the approvals of a
 * Manager or of the Training Manager, and the final decisions for Finance. The status comes from
 * the decision history, see {@link ApprovalService}.
 */
@Service
public class TrainingRequestService {

  private static final int MAX_JUSTIFICATION = 1000;

  private final JdbcTemplate jdbc;
  private final ScopeService scope;
  private final PersonRepository persons;
  private final ApprovalService approvals;
  private final DomainEventPublisher events;

  public TrainingRequestService(JdbcTemplate jdbc, ScopeService scope, PersonRepository persons,
                                ApprovalService approvals, DomainEventPublisher events) {
    this.jdbc = jdbc; this.scope = scope; this.persons = persons;
    this.approvals = approvals; this.events = events;
  }

  /**
   * One decision. {@code by} and {@code comment} are null for imported decisions: the file names
   * the role only, and its remark describes the import, not the approver's opinion.
   */
  public record DecisionView(String role, String by, boolean approved, String comment,
                             Instant decidedAt) {}

  /** {@code canDecide}: the request waits for the signed-in approver. */
  public record RequestView(String requestId, String employeeName, String trainingName,
                            Instant requestedAt, String justification, String status,
                            boolean canDecide, List<DecisionView> decisions) {}

  /** What Finance sees of a decided request: no justification, comment or learning data. */
  public record DecidedView(String requestId, String employeeName, String trainingName,
                            String outcome, String status, String decidedBy, String decidedByRole,
                            Instant decidedAt, java.math.BigDecimal costEur) {}

  private record Row(String id, Long personId, String employee, String training, Instant created,
                     String justification, List<ApprovalService.Step> steps,
                     List<DecisionView> decisions) {
    String stage() { return ApprovalService.stage(steps); }

    RequestView view(boolean canDecide) {
      return new RequestView(id, employee, training, created, justification,
          ApprovalService.status(steps), canDecide, decisions);
    }
  }

  /** Creates the signed-in employee's own request, waiting for their manager. */
  @Transactional
  public Map<String, String> create(String courseId, String reason) {
    scope.requireRole(Role.Employee);
    Session s = scope.currentSession();
    PersonRow me = me();
    if (courseId == null || courseId.isBlank()) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "a training is required");
    }
    String justification = reason == null || reason.isBlank() ? null : reason.trim();
    if (justification != null && justification.length() > MAX_JUSTIFICATION) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "justification is too long");
    }
    List<Map<String, Object>> course = jdbc.queryForList(
        "SELECT active, cost_eur FROM course WHERE course_id = ?", courseId);
    if (course.isEmpty()) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "unknown course");
    if (!Boolean.TRUE.equals(course.get(0).get("active"))) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "the course is deactivated");
    }
    // One open request per training. The person is locked, so that a double click creates one.
    jdbc.queryForList("SELECT id FROM person WHERE id = ? FOR UPDATE", me.id());
    for (String id : jdbc.queryForList(
        "SELECT request_id FROM training_request WHERE person_id = ? AND course_id = ?",
        String.class, me.id(), courseId)) {
      if (ApprovalService.STEPS.contains(approvals.stageOf(id))) {
        throw new ResponseStatusException(HttpStatus.CONFLICT, "a request for this training is already open");
      }
    }

    String requestId = "REQ-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
    Object cost = course.get(0).get("cost_eur");
    jdbc.update("""
        INSERT INTO training_request(request_id, person_id, course_id, created_at, cost_eur,
          justification, state)
        VALUES (?,?,?,CURRENT_TIMESTAMP,?,?,'Pending')
        """, requestId, me.id(), courseId, cost, justification);

    Map<String, Object> created = new LinkedHashMap<>();
    created.put("course", courseId);
    created.put("costEur", cost);
    events.publish("training.request.created", "request", requestId, null, created,
        s.email(), s.role().name());
    // The manager is notified when known in the HR register.
    String manager = me.managerEmail();
    if (manager != null && !manager.isBlank() && persons.findByEmail(manager).isPresent()) {
      events.publish("approval.step.created", "request", requestId, null,
          Map.of("recipient", manager, "stage", Role.Manager.name()), s.email(), s.role().name());
    }
    return Map.of("requestId", requestId, "status", approvals.statusOf(requestId));
  }

  /** The signed-in person's own requests, newest first. */
  public List<RequestView> mine() {
    scope.requireRole(Role.Employee, Role.Manager, Role.Training);
    long me = me().id();
    return rows(r -> r.personId() != null && r.personId() == me).stream()
        .map(r -> r.view(false)).toList();
  }

  /**
   * Requests of the signed-in approver, those waiting for a decision first. A Manager sees active
   * direct reports; the Training Manager sees what a manager has already approved.
   */
  public List<RequestView> forApprover() {
    scope.requireRole(Role.Manager, Role.Training);
    Role role = scope.currentSession().role();
    Predicate<Row> visible;
    if (role == Role.Manager) {
      Set<Long> reports = scope.peopleIn("DIRECT_REPORTS");
      long me = me().id();
      visible = r -> r.personId() != null && r.personId() != me && reports.contains(r.personId());
    } else {
      visible = r -> r.steps().stream()
          .anyMatch(s -> Role.Manager.name().equals(s.stage()) && s.approved());
    }
    return rows(visible).stream()
        .map(r -> r.view(r.stage().equals(role.name())))
        .sorted(Comparator.comparing(v -> !v.canDecide()))   // stable: newest first within each
        .toList();
  }

  /** Every request with a final decision, latest decision first. Finance only. */
  public List<DecidedView> decided() {
    scope.requireRole(Role.Finance);
    List<DecidedView> out = new ArrayList<>();
    Map<String, java.math.BigDecimal> costs = new HashMap<>();
    jdbc.query("SELECT request_id, cost_eur FROM training_request",
        (RowCallbackHandler) rs -> costs.put(rs.getString(1), rs.getBigDecimal(2)));
    for (Row r : rows(r -> !ApprovalService.STEPS.contains(r.stage()))) {
      boolean accepted = "Approved".equals(r.stage());
      DecisionView last = r.decisions().stream().filter(d -> !d.approved()).findFirst()
          .orElse(r.decisions().get(r.decisions().size() - 1));
      out.add(new DecidedView(r.id(), r.employee(), r.training(), accepted ? "Accepted" : "Rejected",
          ApprovalService.status(r.steps()), last.by(), last.role(), last.decidedAt(), costs.get(r.id())));
    }
    out.sort(Comparator.comparing(DecidedView::decidedAt).reversed());
    return out;
  }

  private PersonRow me() {
    return persons.findByEmail(scope.currentSession().email())
        .orElseThrow(() -> new ResponseStatusException(HttpStatus.FORBIDDEN, "unknown person"));
  }

  private List<Row> rows(Predicate<Row> filter) {
    Map<String, List<ApprovalService.Step>> steps = new HashMap<>();
    Map<String, List<DecisionView>> decisions = new HashMap<>();
    jdbc.query("""
        SELECT d.request_id, d.stage, d.decision, d.decided_by, p.full_name, d.reason, d.decided_at
        FROM approval_decision d LEFT JOIN person p ON p.email_learnova = d.decided_by
        ORDER BY d.decided_at, d.id
        """, (RowCallbackHandler) rs -> {
          String id = rs.getString(1), stage = rs.getString(2), by = rs.getString(4), name = rs.getString(5);
          boolean approved = "Approved".equals(rs.getString(3));
          steps.computeIfAbsent(id, k -> new ArrayList<>()).add(new ApprovalService.Step(stage, approved));
          decisions.computeIfAbsent(id, k -> new ArrayList<>()).add(new DecisionView(
              ApprovalService.title(stage), name == null ? by : name, approved,
              by == null ? null : rs.getString(6), rs.getTimestamp(7).toInstant()));
        });
    return jdbc.query("""
        SELECT r.request_id, r.person_id, COALESCE(p.full_name, r.employee_email, 'Unknown employee'),
          COALESCE(c.title, r.course_id, 'Unknown training'), r.created_at, r.justification
        FROM training_request r
          LEFT JOIN person p ON p.id = r.person_id
          LEFT JOIN course c ON c.course_id = r.course_id
        ORDER BY r.created_at DESC, r.request_id DESC
        """, (rs, i) -> {
          String id = rs.getString(1);
          long person = rs.getLong(2);
          return new Row(id, rs.wasNull() ? null : person, rs.getString(3), rs.getString(4),
              rs.getTimestamp(5).toInstant(), rs.getString(6),
              steps.getOrDefault(id, List.of()), decisions.getOrDefault(id, List.of()));
        }).stream().filter(filter).toList();
  }
}

package com.learnova.hub.approval;

import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Approval of training requests (§5.10, §AT09). The current step and the status always come from
 * the decision history: the Manager decides first, then the Training Manager, and any rejection
 * ends the request. Finance does not approve; it reads the final decisions (ASSUMPTIONS A16).
 */
@Service
public class ApprovalService {

  /** The approval steps in order. Each one is decided by the role of the same name. */
  public static final List<String> STEPS = List.of(Role.Manager.name(), Role.Training.name());

  private static final int MAX_COMMENT = 1000;

  private final JdbcTemplate jdbc;
  private final ScopeService scope;
  private final DomainEventPublisher events;

  public ApprovalService(JdbcTemplate jdbc, ScopeService scope, DomainEventPublisher events) {
    this.jdbc = jdbc; this.scope = scope; this.events = events;
  }

  /** {@code reason} is the approver's optional comment. */
  public record Decision(String requestId, boolean approve, String reason) {}

  /** One recorded decision: the step it belongs to and its outcome. */
  public record Step(String stage, boolean approved) {}

  /** The step that must decide next, or {@code "Approved"} / {@code "Rejected"}. */
  static String stage(List<Step> history) {
    if (history.stream().anyMatch(s -> !s.approved())) return "Rejected";
    for (String step : STEPS) {
      if (history.stream().noneMatch(s -> step.equals(s.stage()))) return step;
    }
    return "Approved";
  }

  /** Status shown to every role, such as "Pending Manager Approval" or "Rejected by Manager". */
  static String status(List<Step> history) {
    for (Step s : history) if (!s.approved()) return "Rejected by " + title(s.stage());
    String stage = stage(history);
    return "Approved".equals(stage) ? stage : "Pending " + title(stage) + " Approval";
  }

  /** Business title of the role that decides a step. */
  static String title(String stage) {
    return Role.Training.name().equals(stage) ? "Training Manager" : stage;
  }

  public String stageOf(String requestId) {
    return stage(history(requestId));
  }

  public String statusOf(String requestId) {
    return status(history(requestId));
  }

  private List<Step> history(String requestId) {
    return jdbc.query(
        "SELECT stage, decision FROM approval_decision WHERE request_id=? ORDER BY decided_at, id",
        (rs, i) -> new Step(rs.getString(1), "Approved".equals(rs.getString(2))), requestId);
  }

  /**
   * Records the decision of the current step and returns the next one. A Manager decides only for
   * active direct reports. The request is locked, so that a step is decided only once.
   */
  @Transactional
  public String decide(Decision d) {
    scope.requireRole(Role.Manager, Role.Training);
    Session s = scope.currentSession();
    if (d == null || d.requestId() == null) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "a request is required");
    }
    String comment = d.reason() == null || d.reason().isBlank() ? null : d.reason().trim();
    if (comment != null && comment.length() > MAX_COMMENT) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "the comment is too long");
    }
    if (jdbc.queryForList("SELECT id FROM training_request WHERE request_id=? FOR UPDATE",
        Long.class, d.requestId()).isEmpty()) {
      throw new ResponseStatusException(HttpStatus.NOT_FOUND, "unknown request");
    }
    String requester = requesterOf(d.requestId());
    if (s.role() == Role.Manager) {
      if (requester == null || requester.equalsIgnoreCase(s.email())) {
        throw new ResponseStatusException(HttpStatus.FORBIDDEN, "not a direct report");
      }
      scope.requirePersonScope(requester);
    }
    String step = stageOf(d.requestId());
    if (!step.equals(s.role().name())) {
      throw new ResponseStatusException(HttpStatus.CONFLICT, "stage=" + step + " but role=" + s.role());
    }

    jdbc.update("""
            INSERT INTO approval_decision(request_id, stage, decided_by, decided_role, decision, reason)
            VALUES(?,?,?,?,?,?)
            """,
        d.requestId(), step, s.email(), s.role().name(), d.approve() ? "Approved" : "Rejected", comment);
    String next = stageOf(d.requestId());
    boolean decided = !STEPS.contains(next);
    // The KPIs count requests by this state, which is always derived from the history.
    jdbc.update("UPDATE training_request SET state=? WHERE request_id=?",
        decided ? next : "Pending", d.requestId());

    Map<String, Object> after = new LinkedHashMap<>();
    if (requester != null) after.put("recipient", requester);
    after.put("stage", step);
    after.put("status", statusOf(d.requestId()));
    events.publish(!d.approve() ? "approval.decided.rejected"
            : decided ? "approval.decided.approved" : "approval.step.approved",
        "request", d.requestId(), null, after, s.email(), s.role().name());
    return next;
  }

  private String requesterOf(String requestId) {
    List<String> email = jdbc.queryForList(
        "SELECT p.email_learnova FROM training_request r JOIN person p ON p.id = r.person_id WHERE r.request_id=?",
        String.class, requestId);
    return email.isEmpty() ? null : email.get(0);
  }
}

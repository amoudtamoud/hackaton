package com.learnova.hub.assignment;

import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.sql.Date;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import java.util.UUID;

/**
 * Assignments (§AT01, §5.11). Mandatory/recommended, individual or bulk.
 * Emits events so audit + notifications pick them up.
 */
@Service
public class AssignmentService {

  private final JdbcTemplate jdbc;
  private final PersonRepository persons;
  private final ScopeService scope;
  private final DomainEventPublisher events;

  public AssignmentService(JdbcTemplate jdbc, PersonRepository persons,
                           ScopeService scope, DomainEventPublisher events) {
    this.jdbc = jdbc; this.persons = persons; this.scope = scope; this.events = events;
  }

  public record AssignBody(String email, String courseId, boolean mandatory, LocalDate targetDate) {}

  public String assign(AssignBody body) {
    // RBAC — Manager may only assign to direct reports; Training may assign to anyone.
    Session s = scope.currentSession();
    scope.requirePersonScope(body.email());

    PersonRow p = persons.findByEmail(body.email()).orElseThrow(() ->
        new ResponseStatusException(HttpStatus.BAD_REQUEST, "unknown person"));
    if (body.mandatory() && body.targetDate() == null) {
      throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "mandatory assignment requires a target date");
    }
    // §5.14: a deactivated course accepts no new assignment.
    Boolean active = jdbc.query("SELECT active FROM course WHERE course_id = ?",
        rs -> rs.next() ? rs.getBoolean(1) : null, body.courseId());
    if (active == null) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "unknown course");
    if (!active) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "the course is deactivated");
    String uid = UUID.randomUUID().toString();
    jdbc.update("""
            INSERT INTO assignment(assignment_uid, person_id, course_id, mandatory, target_date, source, status,
              employee_email, assignment_type, resolution)
            VALUES (?,?,?,?,?,?,?,?,?,'MATCHED')
            """,
        uid, p.id(), body.courseId(), body.mandatory(),
        body.targetDate() == null ? null : Date.valueOf(body.targetDate()),
        s.role().name(), "Active", p.emailLearnova(), body.mandatory() ? "Mandatory" : "Recommendation");
    String ev = body.mandatory() ? "assignment.created.mandatory" : "assignment.recommended";
    events.publish(ev, "assignment", uid,
        null,
        Map.of("recipient", p.emailLearnova(),
               "course", body.courseId(),
               "target", String.valueOf(body.targetDate())),
        s.email(), s.role().name());
    return uid;
  }

  public int bulkAssignByBu(String bu, String courseId, boolean mandatory, LocalDate target) {
    scope.requireRole(com.learnova.hub.security.Role.Training);
    List<PersonRow> ps = persons.active().stream().filter(p -> bu.equalsIgnoreCase(p.businessUnit())).toList();
    int n = 0;
    for (PersonRow p : ps) {
      assign(new AssignBody(p.emailLearnova(), courseId, mandatory, target));
      n++;
    }
    return n;
  }
}

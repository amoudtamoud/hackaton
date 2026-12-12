package com.learnova.hub.certification;

import com.learnova.hub.event.DomainEventPublisher;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** §5.7 Certifications. Register / validate / renew. */
@RestController
@RequestMapping("/api/certifications")
public class CertificationController {

  private final JdbcTemplate jdbc;
  private final ScopeService scope;
  private final DomainEventPublisher events;

  public CertificationController(JdbcTemplate jdbc, ScopeService scope, DomainEventPublisher events) {
    this.jdbc = jdbc; this.scope = scope; this.events = events;
  }

  public record CertBody(String certificationId, String name, String issuer,
                         java.time.LocalDate obtainedDate, java.time.LocalDate expirationDate,
                         boolean roleRelevant, String replacesId, Double costEur) {}

  @PostMapping("/register")
  public int register(@RequestBody CertBody b) {
    Session s = scope.currentSession();
    scope.requirePersonScope(s.email());
    jdbc.update("""
        INSERT INTO certification(certification_id, employee_email, name, issuer,
          obtained_date, expiration_date, role_relevant, validation_state, replaces_id, cost_eur)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        """,
        b.certificationId(), s.email(), b.name(), b.issuer(),
        toDate(b.obtainedDate()), toDate(b.expirationDate()),
        b.roleRelevant(), "Pending",
        b.replacesId(), b.costEur());
    return 1;
  }

  @PostMapping("/{id}/validate")
  public int validate(@PathVariable("id") String certId) {
    scope.requireRole(Role.Training);
    return jdbc.update("UPDATE certification SET validation_state='Validated' WHERE certification_id=?", certId);
  }

  @GetMapping("/mine")
  public List<Map<String,Object>> mine() {
    Session s = scope.currentSession();
    scope.requirePersonScope(s.email());
    return jdbc.queryForList("SELECT * FROM certification WHERE employee_email=? ORDER BY expiration_date NULLS LAST", s.email());
  }

  private static java.sql.Date toDate(java.time.LocalDate ld) {
    return ld == null ? null : java.sql.Date.valueOf(ld);
  }
}

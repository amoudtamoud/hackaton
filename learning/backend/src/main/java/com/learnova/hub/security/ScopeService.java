package com.learnova.hub.security;

import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.util.List;
import java.util.Objects;

/**
 * Centralised authorization check (§1 rule 9, §5.12).
 * Every service entry that touches person-scoped data calls one of these methods.
 */
@Service
public class ScopeService {

  private final PersonRepository persons;

  public ScopeService(PersonRepository persons) {
    this.persons = persons;
  }

  public Session currentSession() {
    var auth = SecurityContextHolder.getContext().getAuthentication();
    if (auth == null || !(auth.getPrincipal() instanceof Session s)) {
      throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "no session");
    }
    return s;
  }

  /** Verify the current user may read/write about {@code targetEmail}. 403 on violation. */
  public void requirePersonScope(String targetEmail) {
    Session s = currentSession();
    switch (s.role()) {
      case Training -> { /* company-wide */ }
      case Employee -> {
        if (!Objects.equals(s.email(), targetEmail)) throw forbidden("employee scope");
      }
      case Manager -> {
        var me = persons.findByEmail(s.email()).orElseThrow(() -> forbidden("unknown manager"));
        List<PersonRow> reports = persons.activeReportsOf(me.emailLearnova());
        boolean ok = reports.stream().anyMatch(p -> Objects.equals(p.emailLearnova(), targetEmail))
                      || Objects.equals(s.email(), targetEmail);
        if (!ok) throw forbidden("manager scope");
      }
      case Finance -> {
        // Finance can only access approval cost context; direct person reads denied.
        throw forbidden("finance has no learning history");
      }
    }
  }

  /** The person of the current session. 403 when the register does not know them. */
  public PersonRow currentPerson() {
    Session s = currentSession();
    return persons.findByEmail(s.email()).orElseThrow(() -> forbidden("unknown person"));
  }

  /**
   * People the current session may read in a scope: PERSONAL is the user, DIRECT_REPORTS their
   * active direct reports, COMPANY everyone (Training only). Finance reads no learning data.
   * A scope wider than the role allows is refused, never narrowed silently.
   */
  public java.util.Set<Long> peopleIn(String scope) {
    Session s = currentSession();
    if (s.role() == Role.Finance) throw forbidden("finance has no learning data");
    PersonRow me = currentPerson();
    return switch (scope == null ? "" : scope) {
      case "PERSONAL" -> java.util.Set.of(me.id());
      case "DIRECT_REPORTS" -> {
        if (s.role() == Role.Employee) throw forbidden("employee scope");
        yield persons.activeReportsOf(me.emailLearnova()).stream().map(PersonRow::id)
            .collect(java.util.stream.Collectors.toSet());
      }
      case "COMPANY" -> {
        if (s.role() != Role.Training) throw forbidden("company scope");
        yield persons.findAll().stream().map(PersonRow::id)
            .collect(java.util.stream.Collectors.toSet());
      }
      default -> throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "unknown scope");
    };
  }

  public void requireRole(Role... allowed) {
    Session s = currentSession();
    for (Role r : allowed) if (r == s.role()) return;
    throw forbidden("role " + s.role() + " not in " + java.util.Arrays.toString(allowed));
  }

  private ResponseStatusException forbidden(String why) {
    return new ResponseStatusException(HttpStatus.FORBIDDEN, why);
  }
}

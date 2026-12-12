package com.learnova.hub.security;

import com.learnova.hub.population.PersonRepository;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.util.Map;

/** Demo-session login (§5.12). Role picker, no credentials. */
@RestController
@RequestMapping("/api/session")
public class SessionController {

  private final JwtService jwt;
  private final PersonRepository persons;
  private final ScopeService scope;

  public SessionController(JwtService jwt, PersonRepository persons, ScopeService scope) {
    this.jwt = jwt;
    this.persons = persons;
    this.scope = scope;
  }

  public record LoginBody(String email, String role) {}

  @PostMapping
  public ResponseEntity<?> login(@RequestBody LoginBody body) {
    Role role;
    try { role = Role.valueOf(body.role()); }
    catch (IllegalArgumentException ex) {
      return ResponseEntity.badRequest().body(Map.of("error", "unknown role"));
    }
    // allow login even if person is not in DB yet (so demo works before import)
    String code = persons.findByEmail(body.email()).map(p -> p.learnovaCode()).orElse("UNK");
    Session s = new Session(body.email(), role, code);
    return ResponseEntity.ok(Map.of(
        "token", jwt.issue(s),
        "role", role.name(),
        "email", s.email(),
        "code", s.personCode()));
  }

  @GetMapping("/me")
  public Session me() {
    return scope.currentSession();
  }
}

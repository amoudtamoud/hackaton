package com.learnova.hub.identity;

import com.learnova.hub.population.PersonRepository;
import com.learnova.hub.population.PersonRow;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.util.List;
import java.util.Locale;
import java.util.Optional;

/**
 * Identity by email only (§5.3, §Phase 3 — "join by email, never by ExternalId").
 * Steps: normalise email, match <code>person.email_learnova/email/client_email</code>, then alias history.
 */
@Service
public class IdentityResolver {

  private final PersonRepository persons;
  private final JdbcTemplate jdbc;

  public IdentityResolver(PersonRepository persons, JdbcTemplate jdbc) {
    this.persons = persons;
    this.jdbc = jdbc;
  }

  public Optional<PersonRow> resolve(String rawEmail) {
    if (rawEmail == null) return Optional.empty();
    String email = rawEmail.trim().toLowerCase(Locale.ROOT);
    if (email.isEmpty()) return Optional.empty();

    Optional<PersonRow> direct = persons.findByEmail(email);
    if (direct.isPresent()) return direct;

    // via alias
    List<Long> ids = jdbc.queryForList(
        "SELECT person_id FROM email_alias WHERE email=?", Long.class, email);
    if (ids.size() == 1) {
      return jdbc.queryForObject("SELECT learnova_code FROM person WHERE id=?", String.class, ids.get(0)) != null
          ? persons.findByCode(jdbc.queryForObject("SELECT learnova_code FROM person WHERE id=?", String.class, ids.get(0)))
          : Optional.empty();
    }
    return Optional.empty();
  }
}

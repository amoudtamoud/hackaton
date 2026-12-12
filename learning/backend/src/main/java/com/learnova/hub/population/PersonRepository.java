package com.learnova.hub.population;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

import java.sql.Date;
import java.util.List;
import java.util.Optional;

@Repository
public class PersonRepository {

  private final JdbcTemplate jdbc;

  public PersonRepository(JdbcTemplate jdbc) { this.jdbc = jdbc; }

  private static final RowMapper<PersonRow> MAP = (rs, i) -> new PersonRow(
      rs.getLong("id"),
      rs.getString("learnova_code"),
      rs.getString("full_name"),
      rs.getString("email_learnova"),
      rs.getString("email"),
      rs.getString("client_email"),
      rs.getString("employee_type"),
      rs.getString("business_unit"),
      rs.getString("other_bu"),
      rs.getString("role"),
      rs.getString("job_title"),
      rs.getString("gender"),
      rs.getDate("born_on")   == null ? null : rs.getDate("born_on").toLocalDate(),
      rs.getDate("entry_date")== null ? null : rs.getDate("entry_date").toLocalDate(),
      rs.getDate("internalization_date")== null ? null : rs.getDate("internalization_date").toLocalDate(),
      rs.getDate("leave_date")== null ? null : rs.getDate("leave_date").toLocalDate(),
      rs.getString("manager_email"),
      rs.getBoolean("is_active"),
      (Integer) rs.getObject("source_row")
  );

  public Optional<PersonRow> findByEmail(String email) {
    List<PersonRow> rs = jdbc.query(
        "SELECT * FROM person WHERE email_learnova=? OR email=? OR client_email=?",
        MAP, email, email, email);
    return rs.isEmpty() ? Optional.empty() : Optional.of(rs.get(0));
  }

  public Optional<PersonRow> findByCode(String code) {
    List<PersonRow> rs = jdbc.query("SELECT * FROM person WHERE learnova_code=?", MAP, code);
    return rs.isEmpty() ? Optional.empty() : Optional.of(rs.get(0));
  }

  /** In register order, so that outputs built from it are identical on every run. */
  public List<PersonRow> findAll() { return jdbc.query("SELECT * FROM person ORDER BY id", MAP); }

  public List<PersonRow> active() {
    // Ordered, so that rates list their contributing people in a stable order.
    return jdbc.query("SELECT * FROM person WHERE is_active = TRUE ORDER BY id", MAP);
  }

  public List<PersonRow> activeReportsOf(String managerEmailLearnova) {
    return jdbc.query(
        "SELECT * FROM person WHERE is_active = TRUE AND manager_email = ?",
        MAP, managerEmailLearnova);
  }

  public long upsert(PersonRow p) {
    int n = jdbc.update("""
            UPDATE person SET
              learnova_code=?, email_learnova=?, full_name=?, email=?, client_email=?, employee_type=?, business_unit=?, other_bu=?,
              role=?, job_title=?, gender=?, born_on=?, entry_date=?, internalization_date=?,
              leave_date=?, manager_email=?, is_active=?, source_row=?
            WHERE learnova_code=? OR email_learnova=?
              OR id IN (SELECT person_id FROM email_alias WHERE email=? AND source='movement')
            """,
        p.learnovaCode(), p.emailLearnova(), p.fullName(), p.email(), p.clientEmail(), p.employeeType(), p.businessUnit(), p.otherBu(),
        p.role(), p.jobTitle(), p.gender(),
        p.bornOn()  == null ? null : Date.valueOf(p.bornOn()),
        p.entryDate()== null ? null : Date.valueOf(p.entryDate()),
        p.internalizationDate() == null ? null : Date.valueOf(p.internalizationDate()),
        p.leaveDate()== null ? null : Date.valueOf(p.leaveDate()),
        p.managerEmail(), p.isActive(), p.sourceRow(),
        p.learnovaCode(), p.emailLearnova(), p.emailLearnova());
    if (n == 0) {
      jdbc.update("""
              INSERT INTO person(learnova_code, full_name, email_learnova, email, client_email, employee_type,
                business_unit, other_bu, role, job_title, gender, born_on, entry_date,
                internalization_date, leave_date, manager_email, is_active, source_row)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
          p.learnovaCode(), p.fullName(), p.emailLearnova(), p.email(), p.clientEmail(), p.employeeType(),
          p.businessUnit(), p.otherBu(), p.role(), p.jobTitle(), p.gender(),
          p.bornOn()  == null ? null : Date.valueOf(p.bornOn()),
          p.entryDate()== null ? null : Date.valueOf(p.entryDate()),
          p.internalizationDate() == null ? null : Date.valueOf(p.internalizationDate()),
          p.leaveDate()== null ? null : Date.valueOf(p.leaveDate()),
          p.managerEmail(), p.isActive(), p.sourceRow());
    }
    return jdbc.queryForObject("SELECT id FROM person WHERE learnova_code=?", Long.class, p.learnovaCode());
  }
}

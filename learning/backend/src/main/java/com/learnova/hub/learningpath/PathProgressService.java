package com.learnova.hub.learningpath;

import com.learnova.hub.config.ReferenceDateProvider;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

import java.time.LocalDate;
import java.util.List;
import java.util.Map;

/**
 * §5.9 Learning paths. Progress = completed mandatory modules / total mandatory × 100.
 * Zero mandatory → null (N/A) + validation error, never 100%.
 */
@Service
public class PathProgressService {

  private final JdbcTemplate jdbc;
  private final ReferenceDateProvider refs;

  public PathProgressService(JdbcTemplate jdbc, ReferenceDateProvider refs) {
    this.jdbc = jdbc; this.refs = refs;
  }

  public record PathResult(String pathId, String employeeEmail, Integer completed, Integer totalMandatory,
                           Double progressPct, String errorCode, List<String> evidenceSources) {}

  public PathResult evaluate(String pathId, String employeeEmail) {
    LocalDate ref = refs.referenceDate();
    List<Map<String,Object>> modules = jdbc.queryForList(
        "SELECT module_id, course_id, mandatory FROM path_module WHERE path_id=?", pathId);
    List<Map<String,Object>> mandatory = modules.stream()
        .filter(m -> Boolean.TRUE.equals(m.get("mandatory"))).toList();
    if (mandatory.isEmpty()) {
      return new PathResult(pathId, employeeEmail, 0, 0, null, "PATH_NO_MANDATORY_MODULES", List.of());
    }
    // The person behind the session email, also through a historical alias.
    List<Long> people = jdbc.queryForList("""
        SELECT id FROM person WHERE email_learnova = ? OR email = ? OR client_email = ?
        UNION SELECT person_id FROM email_alias WHERE email = ?
        """, Long.class, employeeEmail, employeeEmail, employeeEmail, employeeEmail);
    if (people.size() != 1) {
      return new PathResult(pathId, employeeEmail, null, mandatory.size(), null,
          people.isEmpty() ? "PATH_PERSON_UNKNOWN" : "PATH_PERSON_AMBIGUOUS", List.of());
    }
    int completed = 0;
    List<String> evidence = new java.util.ArrayList<>();
    for (var m : mandatory) {
      String cid = (String) m.get("course_id");
      // A module counts once, whatever the number of attempts, with its earliest evidence.
      List<String> rows = jdbc.queryForList("""
          SELECT source_natural_key FROM learning_activity
          WHERE person_id = ? AND course_id = ? AND completed = TRUE
            AND completed_at IS NOT NULL AND completed_at < ?
          ORDER BY completed_at, source_natural_key
          """, String.class, people.get(0), cid,
          java.sql.Timestamp.valueOf(ref.plusDays(1).atStartOfDay()));
      if (!rows.isEmpty()) {
        completed++;
        evidence.add(m.get("module_id") + "=" + rows.get(0));
      }
    }
    double pct = 100.0 * completed / mandatory.size();
    return new PathResult(pathId, employeeEmail, completed, mandatory.size(), pct, null, evidence);
  }
}

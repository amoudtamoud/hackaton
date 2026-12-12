package com.learnova.hub.catalogue;

import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** §5.14 Catalogue. Create/edit/search/filter/deactivate — never delete. */
@RestController
@RequestMapping("/api/catalogue")
public class CatalogueController {

  private final JdbcTemplate jdbc;
  private final ScopeService scope;

  public CatalogueController(JdbcTemplate jdbc, ScopeService scope) {
    this.jdbc = jdbc; this.scope = scope;
  }

  public record CourseBody(String courseId, String title, String description, String category,
                           String provider, String providerContentId, String url,
                           Double durationHours, Double costEur, Boolean active) {}

  @GetMapping
  public List<Map<String,Object>> list(
      @RequestParam(required = false) String q,
      @RequestParam(required = false) String provider,
      @RequestParam(required = false) Boolean active) {
    StringBuilder sql = new StringBuilder("SELECT * FROM course WHERE 1=1");
    java.util.List<Object> args = new java.util.ArrayList<>();
    if (q != null) {
      sql.append(" AND (LOWER(title) LIKE ? OR LOWER(description) LIKE ?)");
      args.add("%" + q.toLowerCase() + "%"); args.add("%" + q.toLowerCase() + "%");
    }
    if (provider != null) { sql.append(" AND provider=?"); args.add(provider); }
    if (active != null)   { sql.append(" AND active=?"); args.add(active); }
    sql.append(" ORDER BY title ASC");
    return jdbc.queryForList(sql.toString(), args.toArray());
  }

  @PostMapping
  public int upsert(@RequestBody CourseBody b) {
    scope.requireRole(Role.Training);
    // validation (§5.14): active courses require provider + URL
    if (Boolean.TRUE.equals(b.active())) {
      if (b.provider() == null || b.provider().isBlank())
        throw new IllegalArgumentException("active course requires provider");
      if (b.url() == null || b.url().isBlank())
        throw new IllegalArgumentException("active course requires url");
    }
    int updated = jdbc.update("""
        UPDATE course SET title=?, description=?, category=?, provider=?,
          provider_content_id=?, url=?, duration_hours=?, cost_eur=?, active=COALESCE(?, active)
        WHERE course_id=?
        """,
        b.title(), b.description(), b.category(), b.provider(),
        b.providerContentId(), b.url(), b.durationHours(), b.costEur(), b.active(),
        b.courseId());
    if (updated == 0) {
      jdbc.update("""
          INSERT INTO course(course_id, title, description, category, provider,
              provider_content_id, url, duration_hours, cost_eur, active)
          VALUES(?,?,?,?,?,?,?,?,?,COALESCE(?, TRUE))
          """,
          b.courseId(), b.title(), b.description(), b.category(), b.provider(),
          b.providerContentId(), b.url(), b.durationHours(), b.costEur(), b.active());
    }
    return 1;
  }

  @PostMapping("/{id}/deactivate")
  public int deactivate(@PathVariable("id") String courseId) {
    scope.requireRole(Role.Training);
    return jdbc.update("UPDATE course SET active = FALSE WHERE course_id=?", courseId);
  }
}

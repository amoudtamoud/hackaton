package com.learnova.hub.access;

import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/**
 * §5.14 Platform access. Shows activity association separately from entitlement.
 * Entitlement = Platform_Access.csv (Active/Inactive/Unknown). Activity never grants access.
 */
@RestController
@RequestMapping("/api/access")
public class AccessController {

  private final JdbcTemplate jdbc;
  private final ScopeService scope;

  public AccessController(JdbcTemplate jdbc, ScopeService scope) {
    this.jdbc = jdbc; this.scope = scope;
  }

  @GetMapping("/mine")
  public List<Map<String,Object>> mine() {
    Session s = scope.currentSession();
    scope.requirePersonScope(s.email());
    List<Map<String,Object>> entitlements = jdbc.queryForList(
        "SELECT provider, state, renewal_date FROM platform_access WHERE employee_email=?",
        s.email());
    List<Map<String,Object>> activity = jdbc.queryForList(
        """
        SELECT DISTINCT source AS provider, MAX(last_access_at) AS last_access
        FROM learning_activity WHERE person_email=? GROUP BY source
        """,
        s.email());
    return List.of(Map.of("entitlement", entitlements, "activity", activity));
  }
}

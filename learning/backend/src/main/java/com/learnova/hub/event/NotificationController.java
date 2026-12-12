package com.learnova.hub.event;

import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api/notifications")
public class NotificationController {

  private final JdbcTemplate jdbc;
  private final ScopeService scope;

  public NotificationController(JdbcTemplate jdbc, ScopeService scope) {
    this.jdbc = jdbc; this.scope = scope;
  }

  @GetMapping
  public List<Map<String,Object>> mine() {
    Session s = scope.currentSession();
    return jdbc.queryForList("""
        SELECT id, kind, title, body, created_at, read_at
        FROM notification WHERE recipient = ? ORDER BY created_at DESC LIMIT 200
        """, s.email());
  }

  @PostMapping("/{id}/read")
  public int markRead(@PathVariable long id) {
    Session s = scope.currentSession();
    return jdbc.update("UPDATE notification SET read_at = CURRENT_TIMESTAMP WHERE id=? AND recipient=? AND read_at IS NULL",
        id, s.email());
  }
}

package com.learnova.hub.event;

import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import org.springframework.http.ResponseEntity;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.io.StringWriter;
import java.util.List;
import java.util.Map;

/**
 * Audit viewer + scoped CSV export (§5.13, AT14).
 * Training sees everything; Employee/Manager see only events whose actor is them.
 */
@RestController
@RequestMapping("/api/audit")
public class AuditController {

  private final JdbcTemplate jdbc;
  private final ScopeService scope;

  public AuditController(JdbcTemplate jdbc, ScopeService scope) {
    this.jdbc = jdbc; this.scope = scope;
  }

  @GetMapping
  public List<Map<String,Object>> list() {
    var s = scope.currentSession();
    if (s.role() == Role.Training) {
      return jdbc.queryForList("SELECT * FROM audit_event ORDER BY occurred_at DESC LIMIT 500");
    }
    return jdbc.queryForList("SELECT * FROM audit_event WHERE actor=? ORDER BY occurred_at DESC LIMIT 500", s.email());
  }

  @GetMapping("/export.csv")
  public ResponseEntity<byte[]> export() {
    List<Map<String,Object>> rows = list();
    StringWriter w = new StringWriter();
    w.write("occurred_at,actor,role,event_type,entity,entity_id\r\n");
    for (var r : rows) {
      w.write(String.format("%s,%s,%s,%s,%s,%s\r\n",
          esc(r.get("occurred_at")), esc(r.get("actor")), esc(r.get("actor_role")),
          esc(r.get("event_type")), esc(r.get("entity")), esc(r.get("entity_id"))));
    }
    return ResponseEntity.ok()
        .header("Content-Disposition", "attachment; filename=\"audit_export.csv\"")
        .body(("﻿" + w.toString()).getBytes(java.nio.charset.StandardCharsets.UTF_8));
  }

  private static String esc(Object o) {
    if (o == null) return "";
    String s = o.toString();
    if (s.contains(",") || s.contains("\"") || s.contains("\n")) {
      return "\"" + s.replace("\"", "\"\"") + "\"";
    }
    return s;
  }
}

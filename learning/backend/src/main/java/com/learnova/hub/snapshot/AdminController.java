package com.learnova.hub.snapshot;

import com.learnova.hub.event.NotificationListener;
import com.learnova.hub.ifcam.DirectoryCsvWriter;
import com.learnova.hub.ifcam.DirectoryRow;
import com.learnova.hub.ifcam.DirectorySyncService;
import com.learnova.hub.ingestion.HrImporter;
import com.learnova.hub.population.MovementApplier;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import com.learnova.hub.config.ReferenceDateProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** §Phase 12 admin endpoints. AT05, AT16. */
@RestController
@RequestMapping("/api/admin")
public class AdminController {

  private final ScopeService scope;
  private final InitializationService initialization;
  private final JdbcTemplate jdbc;


  public AdminController(ScopeService scope, InitializationService initialization,
                         JdbcTemplate jdbc) {
    this.scope = scope; this.initialization = initialization; this.jdbc = jdbc;
  }

  @PostMapping("/initialize")
  public Map<String,Object> initialize() throws IOException {
    scope.requireRole(Role.Training);
    return initialization.initialize();
  }

  @PostMapping("/test-copy")
  public Map<String,Object> testCopy() {
    scope.requireRole(Role.Training);
    // Document-only: in production this clones the DB (CREATE DATABASE … TEMPLATE …).
    // Here we instead record a snapshot marker in parameter.
    jdbc.update("""
        INSERT INTO parameter(key_,value_) VALUES('snapshot_at', ?)
        ON CONFLICT (key_) DO UPDATE SET value_ = EXCLUDED.value_
        """, java.time.Instant.now().toString());
    return Map.of("snapshotMarker", "snapshot_at=" + java.time.Instant.now());
  }

  @PostMapping("/restore")
  public Map<String,Object> restore() throws IOException {
    scope.requireRole(Role.Training);
    // Re-run deterministic sync; AT05/AT16: outputs should match baseline byte-for-byte.
    return initialize();
  }
}

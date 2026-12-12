package com.learnova.hub.ifcam;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.security.Role;
import com.learnova.hub.security.ScopeService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;

/** AT03 endpoint: Training-only. */
@RestController
@RequestMapping("/api/ifcam")
public class IfcamController {

  private final ScopeService scope;
  private final DirectorySyncService sync;
  private final ReferenceDateProvider refs;

  @Value("${learnova.data.input-dir}")  private String inputDir;
  @Value("${learnova.data.output-dir}") private String outputDir;

  public IfcamController(ScopeService scope, DirectorySyncService sync, ReferenceDateProvider refs) {
    this.scope = scope; this.sync = sync; this.refs = refs;
  }

  @PostMapping("/sync")
  public ResponseEntity<?> run() throws IOException {
    scope.requireRole(Role.Training);
    Path previous = Path.of(inputDir, "generic_KLx_AC_PIFOR_20261106.csv");
    List<DirectoryRow> prev = sync.loadAndNormalisePrevious(previous);
    DirectorySyncService.SyncResult res = sync.compute(
        new DirectorySyncService.SyncInput(prev, refs.referenceDate(), "I9000035"));
    Path outDir = Path.of(outputDir);
    DirectoryCsvWriter.writeDirectory(outDir.resolve("IFCAM_Directory.csv"), res.finalRows());
    DirectoryCsvWriter.writeChangeReport(outDir.resolve("IFCAM_Change_Report.csv"), res.changes());
    return ResponseEntity.ok(Map.of(
        "counts", res.counts(),
        "exceptions", res.exceptions().size()));
  }

  @GetMapping(value = "/directory.csv", produces = MediaType.TEXT_PLAIN_VALUE)
  public ResponseEntity<byte[]> directoryCsv() throws IOException {
    scope.requireRole(Role.Training);
    return downloadFile(Path.of(outputDir, "IFCAM_Directory.csv"));
  }

  @GetMapping(value = "/change-report.csv", produces = MediaType.TEXT_PLAIN_VALUE)
  public ResponseEntity<byte[]> changeReport() throws IOException {
    scope.requireRole(Role.Training);
    return downloadFile(Path.of(outputDir, "IFCAM_Change_Report.csv"));
  }

  private ResponseEntity<byte[]> downloadFile(Path p) throws IOException {
    if (!Files.exists(p)) return ResponseEntity.notFound().build();
    return ResponseEntity.ok()
        .header("Content-Disposition", "attachment; filename=\"" + p.getFileName() + "\"")
        .body(Files.readAllBytes(p));
  }
}

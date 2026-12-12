package com.learnova.hub.snapshot;

import com.learnova.hub.config.ReferenceDateProvider;
import com.learnova.hub.event.NotificationListener;
import com.learnova.hub.ifcam.DirectoryCsvWriter;
import com.learnova.hub.ifcam.DirectoryRow;
import com.learnova.hub.ifcam.DirectorySyncService;
import com.learnova.hub.ingestion.ActivityImporter;
import com.learnova.hub.ingestion.ContractHistoryImporter;
import com.learnova.hub.ingestion.HrImporter;
import com.learnova.hub.ingestion.IdentityIndex;
import com.learnova.hub.ingestion.ImportRun;
import com.learnova.hub.ingestion.ReferenceDataImporter;
import com.learnova.hub.ingestion.WorkflowImporter;
import com.learnova.hub.population.MovementApplier;
import java.io.IOException;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * Loads every reference dataset in dependency order, then runs the directory synchronization.
 * Repeatable: each import updates records by their source identifier, so a second run adds
 * nothing. Callers check the role; this service does not.
 */
@Service
public class InitializationService {
  public static final String HR_FILE = "KLx360_Employee_ 18 Nov 2026 15_15.xlsx";
  public static final String PREVIOUS_DIRECTORY = "generic_KLx_AC_PIFOR_20261106.csv";
  // Only a specification of the directory columns, not data.
  public static final String COLUMN_SPECIFICATION = "DetailsColonnes_FichierFluxAnnuaireIFCAM.xlsx";

  private final HrImporter hr;
  private final MovementApplier movements;
  private final ReferenceDataImporter references;
  private final ContractHistoryImporter history;
  private final ActivityImporter activities;
  private final WorkflowImporter workflows;
  private final DirectorySyncService sync;
  private final ReferenceDateProvider refs;
  private final NotificationListener notifications;
  private final org.springframework.jdbc.core.JdbcTemplate jdbc;
  private final com.learnova.hub.compliance.ComplianceService compliance;

  @Value("${learnova.data.input-dir}") private String inputDir;
  @Value("${learnova.data.output-dir}") private String outputDir;

  public InitializationService(HrImporter hr, MovementApplier movements,
                               ReferenceDataImporter references, ContractHistoryImporter history,
                               ActivityImporter activities, WorkflowImporter workflows,
                               DirectorySyncService sync, ReferenceDateProvider refs,
                               NotificationListener notifications,
                               org.springframework.jdbc.core.JdbcTemplate jdbc,
                               com.learnova.hub.compliance.ComplianceService compliance) {
    this.hr = hr; this.movements = movements; this.references = references;
    this.history = history; this.activities = activities; this.workflows = workflows;
    this.sync = sync; this.refs = refs; this.notifications = notifications; this.jdbc = jdbc;
    this.compliance = compliance;
  }

  /** One transaction: a failure leaves the database as it was before the call. */
  @org.springframework.transaction.annotation.Transactional(rollbackFor = Exception.class)
  public Map<String, Object> initialize() throws IOException {
    Path in = Path.of(inputDir);
    List<ImportRun.Summary> imports = new ArrayList<>();
    // 1. Reference data: supported units, PIFOR groups, catalogue, mappings, paths.
    imports.add(references.importStructure(in));
    imports.add(references.importPiforList(in));
    imports.add(references.importCatalogue(in));
    imports.add(references.importPiforMapping(in));
    imports.add(references.importPaths(in));
    // 2. Population: register, historical aliases, then movements up to the reference date.
    imports.add(hr.importFile(in.resolve(HR_FILE)));
    imports.add(history.importFile(in));
    imports.add(movements.apply(in.resolve(MovementApplier.FILE)));
    // 3. Records about people, resolved against the population after movements.
    IdentityIndex identity = IdentityIndex.load(jdbc, true);
    imports.add(activities.importIfcam(in, identity));
    imports.add(activities.importLinkedIn(in, identity));
    imports.add(activities.importPluralsight(in, identity));
    imports.add(activities.importSupplementary(in, identity));
    imports.add(workflows.importAssignments(in, identity));
    imports.add(workflows.importRequests(in, identity));
    imports.add(workflows.importApprovals(in));
    imports.add(workflows.importCertifications(in, identity));
    imports.add(workflows.importPlatformAccess(in, identity));
    imports.add(workflows.importPathAssignments(in, identity));

    // 4. Directory synchronization, unchanged.
    List<DirectoryRow> previous = sync.loadAndNormalisePrevious(in.resolve(PREVIOUS_DIRECTORY));
    DirectorySyncService.SyncResult res = sync.compute(
        new DirectorySyncService.SyncInput(previous, refs.referenceDate(), "I9000035"));
    Path out = Path.of(outputDir);
    DirectoryCsvWriter.writeDirectory(out.resolve("baseline").resolve("IFCAM_Directory.csv"), res.finalRows());
    DirectoryCsvWriter.writeChangeReport(out.resolve("baseline").resolve("IFCAM_Change_Report.csv"), res.changes());
    DirectoryCsvWriter.writeDirectory(out.resolve("IFCAM_Directory.csv"), res.finalRows());
    DirectoryCsvWriter.writeChangeReport(out.resolve("IFCAM_Change_Report.csv"), res.changes());
    // Exceptions of the synchronization, kept as diagnostics so that reads never recompute it.
    ImportRun syncRun = ImportRun.start(jdbc, "IFCAM_Directory.csv");
    for (String exception : res.exceptions()) {
      int colon = exception.indexOf(':');
      String kind = colon < 0 ? exception : exception.substring(0, colon);
      String externalId = colon < 0 ? "" : exception.substring(colon + 1);
      syncRun.warn("ifcam." + kind, "Directory synchronization exception", null,
          Map.of("externalId", externalId));
    }
    syncRun.finish();
    // Baseline of obligation statuses, before notifications start (§5.11).
    compliance.recordObligationStates();
    notifications.markInitialized();

    Map<String, Object> result = new LinkedHashMap<>();
    result.put("referenceDate", refs.referenceDate().toString());
    result.put("imports", imports);
    result.put("ifcam.counts", res.counts());
    result.put("ifcam.exceptions", res.exceptions().size());
    result.put("specificationOnly", List.of(COLUMN_SPECIFICATION));
    return result;
  }
}

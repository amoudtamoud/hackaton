package com.learnova.hub.event;

import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * §5.11 Notifications. In-app only. Unique event_key → reprocessing never duplicates.
 * First import is the baseline (no retrospective notifications) — see
 * {@link #initialized} flag toggled by the admin "initialize" endpoint.
 */
@Component
public class NotificationListener {

  private volatile boolean initialized = false;
  private final JdbcTemplate jdbc;

  public NotificationListener(JdbcTemplate jdbc) { this.jdbc = jdbc; }

  public void markInitialized() { this.initialized = true; }

  /**
   * After a restart, a database that was already initialized keeps notifying: the directory
   * synchronization run is the last step of the initialization, just before the baseline.
   */
  @EventListener(org.springframework.boot.context.event.ApplicationReadyEvent.class)
  public void resumeAfterRestart() {
    try {
      Integer done = jdbc.queryForObject(
          "SELECT COUNT(*) FROM import_run WHERE file_name = 'IFCAM_Directory.csv' AND status = 'done'",
          Integer.class);
      if (done != null && done > 0) initialized = true;
    } catch (org.springframework.dao.DataAccessException ignored) {
      // No schema yet: the first initialization sets the baseline.
    }
  }

  @EventListener
  public void on(DomainEvent event) {
    if (!initialized) return;
    switch (event.type()) {
      case "assignment.created.mandatory" ->
          insert(event.entityId() + ":new_mandatory",
              recipient(event), "mandatory_assignment",
              "New mandatory training", "A new mandatory training was assigned to you.");
      case "assignment.recommended" ->
          insert(event.entityId() + ":recommendation",
              recipient(event), "recommendation",
              "Recommended training", "A training was recommended to you.");
      case "obligation.transition.AtRisk" ->
          insert(event.entityId() + ":at_risk",
              recipient(event), "at_risk",
              "Training at risk", "An obligation is approaching its deadline.");
      case "obligation.transition.NonCompliant" ->
          insert(event.entityId() + ":non_compliant",
              recipient(event), "non_compliant",
              "Training overdue", "A mandatory obligation is now overdue.");
      case "approval.step.created" ->
          insert(event.entityId() + ":approval_step",
              recipient(event), "approval_step",
              "Approval needed", "A training request needs your decision.");
      case "approval.step.approved" ->
          insert(event.entityId() + ":approved_by_manager",
              recipient(event), "approval_progress",
              "Request approved by your manager", "Your training request now waits for the Training Manager.");
      case "approval.decided.approved" ->
          insert(event.entityId() + ":approved",
              recipient(event), "approved",
              "Request approved", "Your training request was approved by the Training Manager.");
      case "approval.decided.rejected" ->
          insert(event.entityId() + ":rejected",
              recipient(event), "rejected",
              "Request rejected", "Your training request was rejected by "
                  + ("Manager".equals(event.after().get("stage")) ? "your manager." : "the Training Manager."));
      case "manager.reminder" ->
          insert(event.entityId() + ":reminder",
              recipient(event), "reminder",
              "Reminder from your manager", "Your manager sent you a training reminder.");
      default -> { /* ignore */ }
    }
  }

  private String recipient(DomainEvent e) {
    Object rec = e.after() != null ? e.after().get("recipient") : null;
    return rec == null ? (e.entityId() == null ? "unknown" : e.entityId()) : rec.toString();
  }

  private void insert(String key, String recipient, String kind, String title, String body) {
    // Already created: nothing to do. Not an exception, which would abort the caller's transaction.
    jdbc.update("""
        INSERT INTO notification(event_key, recipient, kind, title, body) VALUES(?,?,?,?,?)
        ON CONFLICT (event_key) DO NOTHING
        """, key, recipient, kind, title, body);
  }
}

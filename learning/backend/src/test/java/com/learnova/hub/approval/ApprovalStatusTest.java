package com.learnova.hub.approval;

import static org.assertj.core.api.Assertions.assertThat;

import com.learnova.hub.approval.ApprovalService.Step;
import java.util.List;
import org.junit.jupiter.api.Test;

/** The status follows from the decision history alone. */
class ApprovalStatusTest {
  private static final Step MANAGER_YES = new Step("Manager", true);

  private static void expect(List<Step> history, String stage, String status) {
    assertThat(ApprovalService.stage(history)).isEqualTo(stage);
    assertThat(ApprovalService.status(history)).isEqualTo(status);
  }

  @Test
  void managerThenTrainingManager() {
    expect(List.of(), "Manager", "Pending Manager Approval");
    expect(List.of(MANAGER_YES), "Training", "Pending Training Manager Approval");
    expect(List.of(MANAGER_YES, new Step("Training", true)), "Approved", "Approved");
  }

  @Test
  void anyRejectionEndsTheRequest() {
    expect(List.of(new Step("Manager", false)), "Rejected", "Rejected by Manager");
    expect(List.of(MANAGER_YES, new Step("Training", false)), "Rejected", "Rejected by Training Manager");
  }

  @Test
  void importedFinanceApprovalsStayApproved() {
    expect(List.of(MANAGER_YES, new Step("Training", true), new Step("Finance", true)),
        "Approved", "Approved");
  }
}

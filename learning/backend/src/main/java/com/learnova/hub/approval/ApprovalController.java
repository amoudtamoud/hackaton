package com.learnova.hub.approval;

import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** Approvals of the Manager and of the Training Manager: their requests and their decisions. */
@RestController
@RequestMapping("/api/approvals")
public class ApprovalController {

  private final ApprovalService svc;
  private final TrainingRequestService requests;

  public ApprovalController(ApprovalService svc, TrainingRequestService requests) {
    this.svc = svc; this.requests = requests;
  }

  @GetMapping
  public List<TrainingRequestService.RequestView> mine() {
    return requests.forApprover();
  }

  @GetMapping("/{requestId}/stage")
  public Map<String,String> stage(@PathVariable String requestId) {
    return Map.of("stage", svc.stageOf(requestId));
  }

  @PostMapping("/decide")
  public Map<String,String> decide(@RequestBody ApprovalService.Decision d) {
    String next = svc.decide(d);
    return Map.of("next", next, "status", svc.statusOf(d.requestId()));
  }
}

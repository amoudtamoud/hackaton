package com.learnova.hub.approval;

import org.springframework.web.bind.annotation.*;

import java.util.List;
import java.util.Map;

/** Training requests: an employee's own ones, and the final decisions for Finance. */
@RestController
@RequestMapping("/api/training-requests")
public class TrainingRequestController {

  private final TrainingRequestService svc;

  public TrainingRequestController(TrainingRequestService svc) { this.svc = svc; }

  public record NewRequest(String courseId, String justification) {}

  @PostMapping
  public Map<String, String> create(@RequestBody NewRequest body) {
    return svc.create(body.courseId(), body.justification());
  }

  @GetMapping("/mine")
  public List<TrainingRequestService.RequestView> mine() { return svc.mine(); }

  @GetMapping("/decided")
  public List<TrainingRequestService.DecidedView> decided() { return svc.decided(); }
}

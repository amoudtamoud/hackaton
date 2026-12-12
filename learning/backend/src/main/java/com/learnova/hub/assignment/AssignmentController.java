package com.learnova.hub.assignment;

import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/assignments")
public class AssignmentController {

  private final AssignmentService svc;

  public AssignmentController(AssignmentService svc) { this.svc = svc; }

  @PostMapping
  public String create(@RequestBody AssignmentService.AssignBody body) {
    return svc.assign(body);
  }

  @PostMapping("/bulk")
  public int bulk(@RequestParam String bu, @RequestParam String courseId,
                  @RequestParam boolean mandatory,
                  @RequestParam(required = false) String target) {
    return svc.bulkAssignByBu(bu, courseId, mandatory,
        target == null ? null : java.time.LocalDate.parse(target));
  }
}

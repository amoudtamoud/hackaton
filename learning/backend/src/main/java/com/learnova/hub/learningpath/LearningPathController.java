package com.learnova.hub.learningpath;

import com.learnova.hub.security.ScopeService;
import com.learnova.hub.security.Session;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api/paths")
public class LearningPathController {

  private final PathProgressService svc;
  private final ScopeService scope;

  public LearningPathController(PathProgressService svc, ScopeService scope) {
    this.svc = svc; this.scope = scope;
  }

  @GetMapping("/{pathId}/mine")
  public PathProgressService.PathResult mine(@PathVariable String pathId) {
    Session s = scope.currentSession();
    scope.requirePersonScope(s.email());
    return svc.evaluate(pathId, s.email());
  }
}

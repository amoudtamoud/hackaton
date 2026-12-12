package com.learnova.hub.approval;

import java.math.BigDecimal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

/** Training spend and budget, for the Finance role only. */
@RestController
@RequestMapping("/api/finance")
public class FinanceController {
  private final FinanceService finance;

  public FinanceController(FinanceService finance) { this.finance = finance; }

  @GetMapping("/summary")
  public FinanceService.Summary summary() { return finance.summary(); }

  public record BudgetBody(BigDecimal amount) {}

  @PutMapping("/budget")
  public FinanceService.Summary budget(@RequestBody BudgetBody body) {
    return finance.setBudget(body == null ? null : body.amount());
  }
}

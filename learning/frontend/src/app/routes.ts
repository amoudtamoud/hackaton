import { Routes } from '@angular/router';
import { LoginComponent } from './pages/login.component';
import { MyLearningComponent } from './pages/my-learning.component';
import { TeamComponent } from './pages/team.component';
import { CompanyComponent } from './pages/company.component';
import { ExecutiveKpisComponent } from './pages/executive-kpis.component';
import { CatalogueComponent } from './pages/catalogue.component';
import { AdminComponent } from './pages/admin.component';
import { AuditComponent } from './pages/audit.component';
import { ApprovalsComponent } from './pages/approvals.component';
import { FinanceDashboardComponent } from './pages/finance-dashboard.component';
import { IntegrityComponent } from './pages/integrity.component';

export const routes: Routes = [
  { path: '',          component: LoginComponent },
  { path: 'mine',      component: MyLearningComponent },
  { path: 'team',      component: TeamComponent },
  { path: 'approvals', component: ApprovalsComponent },
  { path: 'finance',   component: FinanceDashboardComponent },
  { path: 'company',   component: CompanyComponent },
  { path: 'kpis',      component: ExecutiveKpisComponent },
  { path: 'catalogue', component: CatalogueComponent },
  { path: 'admin',     component: AdminComponent },
  { path: 'audit',     component: AuditComponent },
  { path: 'integrity', component: IntegrityComponent },
  { path: '**',        redirectTo: '' }
];

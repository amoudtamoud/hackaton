import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { catchError, throwError } from 'rxjs';

/** Adds the demo session token; an expired or invalid session returns to the role picker. */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const token = localStorage.getItem('learnova.token');
  if (token) {
    req = req.clone({ setHeaders: { Authorization: `Bearer ${token}` } });
  }
  return next(req).pipe(catchError((err: HttpErrorResponse) => {
    const isLogin = req.url.endsWith('/session') && req.method === 'POST';
    if (err.status === 401 && !isLogin && token) {
      localStorage.removeItem('learnova.token');
      localStorage.removeItem('learnova.role');
      localStorage.removeItem('learnova.email');
      window.location.assign('/');
    }
    return throwError(() => err);
  }));
};

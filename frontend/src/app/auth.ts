import { Injectable, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { catchError, throwError } from 'rxjs';
import { Api } from './api';

@Injectable({ providedIn: 'root' })
export class Auth {
  private api = inject(Api);
  readonly user = signal<string | null>(null);
  private checked = false;

  async check(): Promise<boolean> {
    if (this.user()) return true;
    if (this.checked) return false;
    try {
      this.user.set((await this.api.me()).username);
    } catch {
      this.user.set(null);
    }
    this.checked = true;
    return this.user() !== null;
  }

  async login(username: string, password: string): Promise<void> {
    this.user.set((await this.api.login(username, password)).username);
    this.checked = true;
  }

  async logout(): Promise<void> {
    try {
      await this.api.logout();
    } finally {
      this.user.set(null);
      this.checked = true;
    }
  }
}

export const authGuard: CanActivateFn = async () => {
  const auth = inject(Auth);
  const router = inject(Router);
  return (await auth.check()) ? true : router.createUrlTree(['/login']);
};

/** An expired session on any call sends the user back to the login page. */
export const unauthorizedInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(Auth);
  const router = inject(Router);
  return next(req).pipe(
    catchError((err: unknown) => {
      if (err instanceof HttpErrorResponse && err.status === 401 && !req.url.includes('/api/auth/')) {
        auth.user.set(null);
        router.navigateByUrl('/login');
      }
      return throwError(() => err);
    }),
  );
};

import { Component, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Auth } from '../auth';
import { errorMessage } from '../util';

@Component({
  selector: 'app-login',
  template: `
    <form class="login" (submit)="submit($event, user.value, pass.value)">
      <div>
        <div class="brand" style="padding:0">Clipper</div>
        <p class="muted">Entra para ver os diretos e os clips.</p>
      </div>
      @if (error()) {
        <div class="banner" role="alert">{{ error() }}</div>
      }
      <label class="field">
        <span>Utilizador</span>
        <input #user type="text" name="username" autocomplete="username" required autofocus />
      </label>
      <label class="field">
        <span>Palavra-passe</span>
        <input #pass type="password" name="password" autocomplete="current-password" required />
      </label>
      <button class="btn primary" type="submit" [disabled]="busy()">{{ busy() ? 'A entrar…' : 'Entrar' }}</button>
    </form>
  `,
})
export class Login {
  private auth = inject(Auth);
  private router = inject(Router);
  protected busy = signal(false);
  protected error = signal<string | null>(null);

  async submit(event: Event, username: string, password: string): Promise<void> {
    event.preventDefault();
    this.busy.set(true);
    this.error.set(null);
    try {
      await this.auth.login(username, password);
      await this.router.navigateByUrl('/');
    } catch (e) {
      this.error.set(errorMessage(e));
    } finally {
      this.busy.set(false);
    }
  }
}

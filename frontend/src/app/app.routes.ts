import { Routes } from '@angular/router';
import { authGuard } from './auth';

export const routes: Routes = [
  { path: 'login', title: 'Entrar · Clipper', loadComponent: () => import('./pages/login').then((m) => m.Login) },
  {
    path: '',
    canActivate: [authGuard],
    loadComponent: () => import('./shell').then((m) => m.Shell),
    children: [
      { path: '', pathMatch: 'full', title: 'Visão geral · Clipper', loadComponent: () => import('./pages/overview').then((m) => m.Overview) },
      { path: 'streamers', title: 'Streamers · Clipper', loadComponent: () => import('./pages/streamers').then((m) => m.Streamers) },
      { path: 'diretos', title: 'Diretos · Clipper', loadComponent: () => import('./pages/livestreams').then((m) => m.Livestreams) },
      { path: 'temas', title: 'Temas e jogos · Clipper', loadComponent: () => import('./pages/topics').then((m) => m.TopicsPage) },
      { path: 'momentos', title: 'Momentos · Clipper', loadComponent: () => import('./pages/moments').then((m) => m.Moments) },
      { path: 'clips', title: 'Clips · Clipper', loadComponent: () => import('./pages/clips').then((m) => m.ClipsPage) },
      { path: 'definicoes', title: 'Definições · Clipper', loadComponent: () => import('./pages/settings').then((m) => m.SettingsPage) },
      { path: 'integracoes', title: 'Integrações · Clipper', loadComponent: () => import('./pages/integrations').then((m) => m.IntegrationsPage) },
      { path: 'saude', title: 'Saúde do sistema · Clipper', loadComponent: () => import('./pages/health').then((m) => m.HealthPage) },
    ],
  },
  { path: '**', redirectTo: '' },
];

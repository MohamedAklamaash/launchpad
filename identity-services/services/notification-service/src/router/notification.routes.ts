import { Router } from 'express';
import { GetMyNotifications } from '@/controllers/notification.controller';

export const notificationRouter: Router = Router();

notificationRouter.get('/me', GetMyNotifications);

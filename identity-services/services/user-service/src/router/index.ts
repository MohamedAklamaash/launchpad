import { Router } from 'express';
import { userRouter } from './user.routes';
import { healthRouter } from './health.routes';

export const createRoutes = (): Router => {
    const router = Router();

    router.use('/', healthRouter);

    router.use('/users', userRouter);

    return router;
};

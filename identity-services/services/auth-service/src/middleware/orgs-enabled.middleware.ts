import type { NextFunction, Request, Response } from 'express';
import { env } from '@/config/env';

export const requireOrgsEnabled = (_req: Request, res: Response, next: NextFunction) => {
    if (!env.ORGS_ENABLED) {
        res.status(404).json({ message: 'Not Found' });
        return;
    }
    next();
};

export const requireOrgsDisabled = (_req: Request, res: Response, next: NextFunction) => {
    if (env.ORGS_ENABLED) {
        res.status(404).json({ message: 'Not Found' });
        return;
    }
    next();
};

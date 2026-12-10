import { Request, Response, NextFunction } from 'express';
import { HttpError } from '@launchpad/common';
import { resolveCaller } from '@/utils/resolve-caller';
import { ConnectMongoDB } from '@/db';

export const docsAuth = async (req: Request, res: Response, next: NextFunction) => {
    try {
        const payload = resolveCaller(req);
        const client = await ConnectMongoDB();
        const user = await client
            ?.db()
            .collection('notifications')
            .findOne({ user_name: payload.user_name });
        if (!user) {
            res.status(403).send('User not found');
            return;
        }
        next();
    } catch (error) {
        const status = error instanceof HttpError ? error.statusCode : 401;
        res.status(status).send('Invalid token');
    }
};

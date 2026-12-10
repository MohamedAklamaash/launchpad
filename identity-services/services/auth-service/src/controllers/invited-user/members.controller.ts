import { Request, Response } from 'express';
import { HttpError } from '@launchpad/common';
import { USER_ROLE } from '@/types/auth.invited_user.types';
import { getAuthHeader } from '@/utils/auth-header';
import { verifySessionToken } from '@/utils/handle-token';
import { superAdminMiddleware } from '@/utils/super-admin';
import { env } from '@/config/env';
import { invitedUserFacade, rethrowAsHttpError } from './shared';

export const RegisterInvitedUser = async (req: Request, res: Response) => {
    try {
        const token = getAuthHeader(req);
        const { email, password, user_name, infra_id, role } = req.body;
        const payload = verifySessionToken(token);
        const super_user = await superAdminMiddleware(payload);
        if (!super_user.infra_id.includes(infra_id)) {
            throw new HttpError(
                401,
                `Unauthorized, user:${payload.user_name} is not authorized to invite users to ${infra_id}`,
            );
        }
        const { user, otp, preExisting } = await invitedUserFacade.register(
            {
                email,
                password,
                user_name,
                infra_id,
                role: role as USER_ROLE,
            },
            super_user.id,
        );

        const body: Record<string, unknown> = preExisting
            ? { user: { email: user.email } }
            : {
                  user: {
                      id: user.id,
                      email: user.email,
                      user_name: user.user_name,
                      role: user.role,
                      infra_id: user.infra_id,
                      invited_by: user.invited_by,
                      created_at: user.created_at,
                  },
              };
        if (['development', 'test'].includes(env.NODE_ENV)) {
            body.otp = otp;
        }

        return res.status(201).json(body);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const ListInvitedUsers = async (req: Request, res: Response) => {
    try {
        const token = getAuthHeader(req);
        const payload = verifySessionToken(token);
        const invitees = await invitedUserFacade.listInvitedBy(payload.sub);
        return res.status(200).json(
            invitees.map((u) => ({
                id: u.id,
                email: u.email,
                user_name: u.user_name,
                role: u.role,
                roles: u.roles,
                infra_id: u.infra_id,
                is_authenticated: u.is_authenticated,
                created_at: u.created_at,
            })),
        );
    } catch (error: unknown) {
        if (!(error instanceof HttpError)) console.error('ListInvitedUsers failed', error);
        return rethrowAsHttpError(error);
    }
};

export const RemoveMemberFromOrg = async (req: Request, res: Response) => {
    try {
        const token = getAuthHeader(req);
        const payload = verifySessionToken(token);
        const super_user = await superAdminMiddleware(payload);
        const { userId } = req.params as { userId: string };
        const { infra_ids } = (req.body ?? {}) as { infra_ids?: string[] };
        if (infra_ids !== undefined && !Array.isArray(infra_ids)) {
            throw new HttpError(400, 'infra_ids must be an array');
        }
        const result = await invitedUserFacade.removeFromOrg(
            super_user.infra_id,
            userId,
            infra_ids ?? [],
        );
        return res.status(200).json(result);
    } catch (error: unknown) {
        if (!(error instanceof HttpError)) console.error('RemoveMemberFromOrg failed', error);
        return rethrowAsHttpError(error);
    }
};

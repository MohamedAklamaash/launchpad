import { Request, Response } from 'express';
import { getAuthHeader } from '@/utils/auth-header';
import { verifySessionToken } from '@/utils/handle-token';
import { resolveRevokeCallerId } from '@/utils/revoke-authz';
import { invitedUserFacade, rethrowAsHttpError, switchOrgService } from './shared';

const authenticateOTP = async (email: string, otp: string, res: Response, newPassword?: string) => {
    const authRes = await invitedUserFacade.authenticateWithOTP({ email, otp, newPassword });
    return res.status(200).json(authRes);
};

export const LoginUser = async (req: Request, res: Response) => {
    try {
        const { email, password } = req.body;
        const authRes = await invitedUserFacade.login({ email, password });
        return res.status(200).json(authRes);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const AuthenticateOTP = async (req: Request, res: Response) => {
    try {
        const { email, otp } = req.query as { email: string; otp: string };
        return await authenticateOTP(email, otp, res);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const AuthenticateOTPWithBody = async (req: Request, res: Response) => {
    try {
        const { email, otp, new_password } = req.body as {
            email: string;
            otp: string;
            new_password?: string;
        };
        return await authenticateOTP(email, otp, res, new_password);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const RefreshTokenForUser = async (req: Request, res: Response) => {
    try {
        const { token } = req.body;
        const authRes = await invitedUserFacade.refresh(token);
        return res.status(200).json(authRes);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const RevokeRefreshToken = async (req: Request, res: Response) => {
    try {
        const { refreshToken } = (req.body ?? {}) as { refreshToken?: string };
        const userId = resolveRevokeCallerId(req.headers.authorization, refreshToken);
        await invitedUserFacade.revokeRefreshToken(userId);
        return res.status(204).send();
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const SwitchOrg = async (req: Request, res: Response) => {
    try {
        const token = getAuthHeader(req);
        const payload = verifySessionToken(token);
        const { organization_id, refresh_token } = req.body as {
            organization_id: string;
            refresh_token: string;
        };
        const authRes = await switchOrgService.switchOrg({
            callerId: payload.sub,
            refreshToken: refresh_token,
            organizationId: organization_id,
        });
        return res.status(200).json(authRes);
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

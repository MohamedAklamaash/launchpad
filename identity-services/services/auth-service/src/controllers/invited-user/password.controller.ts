import { Request, Response } from 'express';
import { getAuthHeader } from '@/utils/auth-header';
import { verifySessionToken } from '@/utils/handle-token';
import { invitedUserFacade, rethrowAsHttpError } from './shared';

export const ForgotPassword = async (req: Request, res: Response) => {
    const { email } = req.body;
    invitedUserFacade.forgotPassword({ email }).catch((error: unknown) => {
        console.error('ForgotPassword background task failed', error);
    });
    return res.status(202).json({
        message: 'If that email is registered, a verification code has been sent to it.',
    });
};

export const VerifyResetOTP = async (req: Request, res: Response) => {
    try {
        const { email, otp } = req.body;
        const token = await invitedUserFacade.verifyResetOTP({
            email,
            otp,
        });
        return res.status(200).json({ success: true, token });
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const ResetPassword = async (req: Request, res: Response) => {
    try {
        const { token, newPassword } = req.body;
        const success = await invitedUserFacade.resetPassword({
            reset_token: token,
            new_password: newPassword,
        });
        return res.status(200).json({ success });
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

export const UpdatePassword = async (req: Request, res: Response) => {
    try {
        const token = getAuthHeader(req);
        const payload = verifySessionToken(token);
        const { oldPassword, newPassword } = req.body;
        const session = await invitedUserFacade.updatePassword({
            user_id: payload.sub,
            old_password: oldPassword,
            new_password: newPassword,
            org_id: payload.org_id,
            account_id: payload.account_id,
            auth_time: payload.auth_time,
        });

        return res.status(200).json({ ...session, success: true });
    } catch (error: unknown) {
        return rethrowAsHttpError(error);
    }
};

import { HttpError } from '@launchpad/common';
import { InvitedUserFacade } from '@/service/invited-user.facade.service';
import { SwitchOrgService } from '@/service/organizations/switch-org.service';

export const invitedUserFacade = new InvitedUserFacade();
export const switchOrgService = new SwitchOrgService();

export const rethrowAsHttpError = (error: unknown): never => {
    if (error instanceof HttpError) throw error;
    throw new HttpError(500, 'Internal Server Error');
};

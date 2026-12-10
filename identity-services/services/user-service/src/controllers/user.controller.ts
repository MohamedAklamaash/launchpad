import { NextFunction, Request, Response } from 'express';
import { userService } from '@/service/user.service';
import { HttpError } from '@launchpad/common';
import { resolveCaller } from '@/utils/resolve-caller';
import { toPublicMetadata } from '@/utils/public-metadata';
import type { User } from '@/types/user.type';

const MIN_SEARCH_QUERY_LENGTH = 3;
const SEARCH_RESULT_LIMIT = 10;

export interface UserSearchResult {
    user_id: string;
    user_name: string;
    email: string;
    profile_url?: string;
}

const toSearchResult = (user: User): UserSearchResult => ({
    user_id: user.user_id,
    user_name: user.user_name,
    email: user.email,
    profile_url: user.profile_url,
});

export const GetUserById = async (req: Request, res: Response, next: NextFunction) => {
    try {
        const caller = resolveCaller(req);
        const userId = req.params.userId as string;
        if (!userId) {
            throw new HttpError(400, 'User ID is required');
        }
        if (caller.sub !== userId) {
            throw new HttpError(403, 'You may only view your own profile');
        }
        const user = await userService.getUserById(userId);
        res.status(200).json({ ...user, metadata: toPublicMetadata(user.metadata) });
    } catch (error) {
        next(error);
    }
};

export const SearchUsers = async (req: Request, res: Response, next: NextFunction) => {
    try {
        const caller = resolveCaller(req);
        const rawQuery = req.query.q;
        if (Array.isArray(rawQuery)) {
            throw new HttpError(400, "Search query 'q' must be a single string, not a list");
        }
        const query = (rawQuery as string | undefined) ?? '';
        if (query.trim().length < MIN_SEARCH_QUERY_LENGTH) {
            throw new HttpError(
                400,
                `Search query 'q' must be at least ${MIN_SEARCH_QUERY_LENGTH} characters`,
            );
        }

        let callerInfraIds: string[];
        try {
            callerInfraIds = (await userService.getUserById(caller.sub)).infra_id;
        } catch (error) {
            if (error instanceof HttpError && error.statusCode === 404) {
                res.status(200).json([]);
                return;
            }
            throw error;
        }

        const candidates = await userService.searchUsers({
            query,
            limit: SEARCH_RESULT_LIMIT,
            excludeIds: [caller.sub],
            infraIds: callerInfraIds,
        });
        const scoped = candidates
            .filter((user) => user.infra_id.some((infraId) => callerInfraIds.includes(infraId)))
            .map(toSearchResult);

        res.status(200).json(scoped);
    } catch (error) {
        next(error);
    }
};

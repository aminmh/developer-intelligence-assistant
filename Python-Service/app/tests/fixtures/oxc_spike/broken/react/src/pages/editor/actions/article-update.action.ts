import { redirect } from 'react-router';
import type { ActionFunctionArgs, RouterContextProvider } from 'react-router';
import { updateArticle } from '~shared/api/generated/fetch/articles/articles';
import { UpdateArticleBody } from '~shared/api/generated/schemas/updateArticleBody.zod';
import { handleApiError } from '~shared/api/handleApiError';
import { validateSchema } from '~shared/api/validateSchema';

function parseTags(value: FormDataEntryValue | null) {
  if (!value) {
    return undefined;
  }

  const tags = String(value)
